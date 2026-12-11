import os
import re
import json
import hashlib
import secrets
from pathlib import Path
from datetime import datetime, timezone, timedelta
from typing import Optional, Any, Dict, List

from fastapi import FastAPI, Request, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, FileResponse, JSONResponse
from supabase import create_client, Client

# ==========================================================
# 1. INISIALISASI FASTAPI & DIREKTORI
# ==========================================================
app = FastAPI(title="API & Web Absensi Sekolah Bina Ilmu Blora")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

BASE_DIR = Path(__file__).resolve().parent.parent
PUBLIC_DIR = BASE_DIR / "public"

# ==========================================================
# 2. KONEKSI SUPABASE & NAMA TABEL (PREFIX binailmu_)
# ==========================================================
SUPABASE_URL = os.environ.get("SUPABASE_URL", "").strip()
SUPABASE_KEY = os.environ.get("SUPABASE_KEY", "").strip()
WIB = timezone(timedelta(hours=7))

TBL_USERS = "binailmu_users"
TBL_ABSENSI_SISWA = "binailmu_absensi_siswa"
TBL_ABSENSI_GURU = "binailmu_absensi_guru"
TBL_SISWA = "binailmu_siswa"
TBL_KELAS = "binailmu_kelas"
TBL_TAHUN_AJARAN = "binailmu_tahun_ajaran"
TBL_KALENDER = "binailmu_kalender"
TBL_PENGATURAN = "binailmu_pengaturan"

supabase: Optional[Client] = None
if SUPABASE_URL and SUPABASE_KEY:
    try:
        supabase = create_client(SUPABASE_URL, SUPABASE_KEY)
    except Exception as e:
        print("Supabase init error:", e)


def now_wib() -> datetime:
    return datetime.now(WIB)


def today_str() -> str:
    return now_wib().strftime("%Y-%m-%d")


def time_str() -> str:
    return now_wib().strftime("%H:%M:%S")


def hash_pin(pin: str) -> str:
    return hashlib.sha256(str(pin).strip().encode("utf-8")).hexdigest()


def safe_select(primary_table: str, fallback_table: str):
    try:
        return supabase.table(primary_table).select("*").execute()
    except Exception:
        return supabase.table(fallback_table).select("*").execute()


def extract_date_only(raw_tgl: Any) -> str:
    s = str(raw_tgl or "").strip()
    if not s:
        return ""
    if len(s) >= 10 and s[4] == "-" and s[7] == "-":
        return s[:10]
    m = re.match(r"^(\d{1,2})[/-](\d{1,2})[/-](\d{4})", s)
    if m:
        return f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
    return s[:10]


def get_row_date_wib(row: Dict[str, Any]) -> str:
    for col in ("tanggal", "tgl", "date", "created_at", "waktu"):
        val = row.get(col)
        if val:
            d = extract_date_only(val)
            if d:
                return d
    return ""


def normalize_status_code(raw_status: Any) -> str:
    s = str(raw_status or "").strip().upper()
    if s in ("H", "HADIR", "MASUK", "M", "PRESENT"):
        return "H"
    if s in ("S", "SAKIT"):
        return "S"
    if s in ("I", "IZIN", "IJIN"):
        return "I"
    if s in ("A", "ALPHA", "ALFA", "TANPA KETERANGAN"):
        return "A"
    return "H" if s else "A"


def get_tahun_ajaran_terakhir() -> str:
    try:
        res = supabase.table(TBL_TAHUN_AJARAN).select("*").order("id", desc=True).limit(1).execute()
        if res.data and res.data[0].get("tahun_ajaran"):
            return str(res.data[0]["tahun_ajaran"]).strip()
    except Exception:
        pass
    return "2026/2027"


def get_table_columns(table_name: str) -> set:
    try:
        sample = supabase.table(table_name).select("*").order("id", desc=True).limit(1).execute()
        if sample.data:
            return set(sample.data[0].keys())
    except Exception:
        pass
    return set()


def detect_table_schema(table_name: str, is_guru: bool):
    cols = get_table_columns(table_name)
    id_col = "id_target"
    if cols:
        if is_guru and "id_guru" in cols:
            id_col = "id_guru"
        elif not is_guru and "id_siswa" in cols:
            id_col = "id_siswa"
        elif "id_target" in cols:
            id_col = "id_target"
        elif "user_code" in cols:
            id_col = "user_code"

    jam_col = "jam_masuk" if ("jam_masuk" in cols and "jam" not in cols) else "jam"
    return cols, id_col, jam_col


def cari_info_kelas(nama_kelas: str, tahun_ajaran_default: str) -> Dict[str, str]:
    k_clean = str(nama_kelas or "").strip()
    if not k_clean:
        return {"idkelas": "", "kelas": "", "tahun_ajaran": tahun_ajaran_default}
    try:
        res = supabase.table(TBL_KELAS).select("*").order("id", desc=True).execute()
        for r in (res.data or []):
            if str(r.get("kelas") or "").strip().lower() == k_clean.lower():
                return {
                    "idkelas": str(r.get("idkelas") or "").strip(),
                    "kelas": str(r.get("kelas") or k_clean).strip(),
                    "tahun_ajaran": str(r.get("tahun_ajaran") or tahun_ajaran_default).strip(),
                }
    except Exception:
        pass
    slug = re.sub(r"[^a-zA-Z0-9]+", "", k_clean).upper()
    return {
        "idkelas": f"KLS-{slug}",
        "kelas": k_clean,
        "tahun_ajaran": tahun_ajaran_default,
    }


def kumpulkan_semua_siswa() -> List[Dict[str, Any]]:
    semua: List[Dict[str, Any]] = []
    seen_keys = set()
    ta_default = get_tahun_ajaran_terakhir()

    try:
        res = supabase.table(TBL_SISWA).select("*").order("nama").limit(5000).execute()
        for r in (res.data or []):
            r_low = {str(k).strip().lower(): v for k, v in r.items()}
            sid = str(
                r_low.get("id_siswa")
                or r_low.get("nis")
                or r_low.get("user_code")
                or r_low.get("id")
                or ""
            ).strip()
            nama = str(r_low.get("nama") or r_low.get("nama_siswa") or "").strip()
            kelas = str(r_low.get("kelas") or "").strip()
            idkelas = str(r_low.get("idkelas") or "").strip()
            ta = str(r_low.get("tahun_ajaran") or ta_default).strip()
            key = (sid or nama).lower()
            if nama and key not in seen_keys:
                seen_keys.add(key)
                semua.append({
                    "db_id": r.get("id"),
                    "id": sid or str(r.get("id") or ""),
                    "nama": nama,
                    "kelas": kelas,
                    "idkelas": idkelas,
                    "tahun_ajaran": ta,
                    "nis": str(r_low.get("nis") or sid).strip(),
                    "nama_ortu": str(r_low.get("nama_ortu") or "").strip(),
                    "no_wa": str(r_low.get("no_wa") or "").strip(),
                })
    except Exception:
        pass

    try:
        u_res = supabase.table(TBL_USERS).select("*").limit(5000).execute()
        for u in (u_res.data or []):
            u_low = {str(k).strip().lower(): v for k, v in u.items()}
            role_str = str(u_low.get("role") or "").strip().lower()
            if "siswa" in role_str or "murid" in role_str:
                sid = str(u_low.get("user_code") or u_low.get("id_siswa") or u_low.get("id") or "").strip()
                nama = str(u_low.get("nama") or "").strip()
                kelas = str(u_low.get("kelas") or u_low.get("id_terkait") or "").strip()
                key = (sid or nama).lower()
                if nama and key not in seen_keys:
                    seen_keys.add(key)
                    semua.append({
                        "db_id": None,
                        "id": sid,
                        "nama": nama,
                        "kelas": kelas,
                        "idkelas": "",
                        "tahun_ajaran": ta_default,
                        "nis": sid,
                        "nama_ortu": "",
                        "no_wa": "",
                    })
    except Exception:
        pass

    try:
        a_res = supabase.table(TBL_ABSENSI_SISWA).select("*").order("id", desc=True).limit(5000).execute()
        for a in (a_res.data or []):
            a_low = {str(k).strip().lower(): v for k, v in a.items()}
            sid = str(
                a_low.get("id_target")
                or a_low.get("id_siswa")
                or a_low.get("user_code")
                or ""
            ).strip()
            nama = str(a_low.get("nama") or a_low.get("nama_siswa") or "").strip()
            kelas = str(a_low.get("kelas") or "").strip()
            key = (sid or nama).lower()
            if nama and key not in seen_keys:
                seen_keys.add(key)
                semua.append({
                    "db_id": None,
                    "id": sid or nama,
                    "nama": nama,
                    "kelas": kelas,
                    "idkelas": str(a_low.get("idkelas") or "").strip(),
                    "tahun_ajaran": str(a_low.get("tahun_ajaran") or ta_default).strip(),
                    "nis": sid,
                    "nama_ortu": "",
                    "no_wa": "",
                })
    except Exception:
        pass

    return semua


# ==========================================================
# 3. ENDPOINT STATUS API (GET /api)
# ==========================================================
@app.get("/api")
@app.get("/api/")
@app.get("/api/index.py")
async def api_status():
    return {
        "status": "online",
        "service": "API Absensi Sekolah Bina Ilmu Blora (Unified)",
        "supabase_url_terdeteksi": bool(SUPABASE_URL),
        "supabase_key_terdeteksi": bool(SUPABASE_KEY),
        "tahun_ajaran_aktif": get_tahun_ajaran_terakhir(),
        "waktu_wib": now_wib().strftime("%Y-%m-%d %H:%M:%S"),
    }


# ==========================================================
# 4. HANDLER UTAMA POST /api (SEMUA AKSI FRONTEND)
# ==========================================================
@app.post("/api")
@app.post("/api/")
@app.post("/api/index.py")
async def api_handler(request: Request):
    if not supabase:
        return JSONResponse(
            status_code=500,
            content={"ok": False, "message": "Koneksi Supabase belum terkonfigurasi di Vercel Environment Variables."},
        )

    try:
        raw_body = await request.body()
        payload: Dict[str, Any] = json.loads(raw_body.decode("utf-8")) if raw_body else {}
    except Exception:
        return {"ok": False, "message": "Format JSON tidak valid"}

    action = str(payload.get("action", "")).strip()

    try:
        # --------------------------------------------------
        # A. PENGATURAN & BRANDING SEKOLAH
        # --------------------------------------------------
        if action == "getPengaturan":
            try:
                res = supabase.table(TBL_PENGATURAN).select("*").limit(1).execute()
            except Exception:
                res = supabase.table("pengaturan").select("*").limit(1).execute()
            data = res.data[0] if res.data else {}
            data["tahun_ajaran_aktif"] = get_tahun_ajaran_terakhir()
            return {"ok": True, "data": data}

        elif action == "simpanPengaturan":
            row = {
                "id": 1,
                "nama_sekolah": payload.get("nama_sekolah", "SD Bina Ilmu Blora"),
                "alamat_sekolah": payload.get("alamat_sekolah", ""),
                "logo_sekolah": payload.get("logo_sekolah", ""),
                "jam_masuk": payload.get("jam_masuk", "07:15"),
                "jam_pulang": payload.get("jam_pulang", "13:00"),
                "latitude": payload.get("latitude", ""),
                "longitude": payload.get("longitude", ""),
                "radius_meter": payload.get("radius_meter", 100),
            }
            try:
                supabase.table(TBL_PENGATURAN).upsert(row).execute()
            except Exception:
                supabase.table("pengaturan").upsert(row).execute()
            return {"ok": True, "message": "Pengaturan sekolah berhasil disimpan!"}

        # --------------------------------------------------
        # B. MANAJEMEN TAHUN AJARAN
        # --------------------------------------------------
        elif action == "getTahunAjaran":
            res = supabase.table(TBL_TAHUN_AJARAN).select("*").order("id", desc=True).execute()
            rows = res.data or []
            ta_terakhir = rows[0]["tahun_ajaran"] if rows else "2026/2027"
            return {"ok": True, "data": rows, "tahun_ajaran_terakhir": ta_terakhir}

        elif action == "simpanTahunAjaran":
            ta = str(payload.get("tahun_ajaran") or "").strip()
            semester = str(payload.get("semester") or "Ganjil").strip()
            if not ta:
                return {"ok": False, "message": "Nama Tahun Ajaran wajib diisi (contoh: 2026/2027)."}

            try:
                supabase.table(TBL_TAHUN_AJARAN).update({"is_aktif": False}).neq("id", 0).execute()
            except Exception:
                pass

            existing = supabase.table(TBL_TAHUN_AJARAN).select("*").eq("tahun_ajaran", ta).execute().data or []
            if existing:
                supabase.table(TBL_TAHUN_AJARAN).update({
                    "semester": semester,
                    "is_aktif": True
                }).eq("id", existing[0]["id"]).execute()
            else:
                supabase.table(TBL_TAHUN_AJARAN).insert({
                    "tahun_ajaran": ta,
                    "semester": semester,
                    "is_aktif": True
                }).execute()

            return {
                "ok": True,
                "message": f"Tahun Ajaran '{ta} ({semester})' berhasil disimpan dan ditetapkan sebagai default sistem!"
            }

        elif action == "hapusTahunAjaran":
            tid = payload.get("id")
            supabase.table(TBL_TAHUN_AJARAN).delete().eq("id", tid).execute()
            return {"ok": True, "message": "Tahun ajaran berhasil dihapus!"}

        # --------------------------------------------------
        # C. MANAJEMEN KELAS & ANGGOTA SISWA (KEPALA SEKOLAH)
        # --------------------------------------------------
        elif action == "getDataKelasLengkap":
            ta_terakhir = get_tahun_ajaran_terakhir()
            kelas_res = supabase.table(TBL_KELAS).select("*").order("id", desc=True).execute()
            kelas_list = kelas_res.data or []

            semua_siswa = kumpulkan_semua_siswa()
            siswa_by_kelas: Dict[str, List[Dict[str, Any]]] = {}
            for s in semua_siswa:
                k_name = str(s.get("kelas") or "").strip()
                if k_name:
                    siswa_by_kelas.setdefault(k_name.lower(), []).append(s)

            hasil_kelas = []
            for k in kelas_list:
                k_nama = str(k.get("kelas") or "").strip()
                k_id = str(k.get("idkelas") or "").strip()
                anggota = siswa_by_kelas.get(k_nama.lower(), [])
                anggota.sort(key=lambda x: x["nama"].lower())
                hasil_kelas.append({
                    "id": k.get("id"),
                    "idkelas": k_id,
                    "kelas": k_nama,
                    "tahun_ajaran": k.get("tahun_ajaran") or ta_terakhir,
                    "wali_kelas": k.get("wali_kelas") or "",
                    "jumlah_siswa": len(anggota),
                    "daftar_siswa": anggota,
                })

            semua_siswa.sort(key=lambda x: x["nama"].lower())
            return {
                "ok": True,
                "tahun_ajaran_terakhir": ta_terakhir,
                "kelas": hasil_kelas,
                "semua_siswa": semua_siswa,
            }

        elif action == "simpanKelas":
            db_id = payload.get("id")
            idkelas = str(payload.get("idkelas") or "").strip().upper()
            kelas_baru = str(payload.get("kelas") or "").strip()
            tahun_ajaran = str(payload.get("tahun_ajaran") or get_tahun_ajaran_terakhir()).strip()
            wali_kelas = str(payload.get("wali_kelas") or "").strip()

            if not kelas_baru:
                return {"ok": False, "message": "Nama Kelas wajib diisi!"}

            if not idkelas:
                slug = re.sub(r"[^a-zA-Z0-9]+", "", kelas_baru).upper()
                ta_short = tahun_ajaran.split("/")[0] if "/" in tahun_ajaran else tahun_ajaran
                idkelas = f"KLS-{slug}-{ta_short}"

            row_kelas = {
                "idkelas": idkelas,
                "kelas": kelas_baru,
                "tahun_ajaran": tahun_ajaran,
                "wali_kelas": wali_kelas,
            }

            if db_id:
                old_res = supabase.table(TBL_KELAS).select("*").eq("id", db_id).limit(1).execute()
                old_kelas = old_res.data[0]["kelas"] if old_res.data else ""
                supabase.table(TBL_KELAS).update(row_kelas).eq("id", db_id).execute()

                if old_kelas and old_kelas != kelas_baru:
                    siswa_cols = get_table_columns(TBL_SISWA)
                    upd_s: Dict[str, Any] = {"kelas": kelas_baru}
                    if "idkelas" in siswa_cols:
                        upd_s["idkelas"] = idkelas
                    if "tahun_ajaran" in siswa_cols:
                        upd_s["tahun_ajaran"] = tahun_ajaran
                    supabase.table(TBL_SISWA).update(upd_s).eq("kelas", old_kelas).execute()

                    absen_cols = get_table_columns(TBL_ABSENSI_SISWA)
                    upd_a: Dict[str, Any] = {"kelas": kelas_baru}
                    if "idkelas" in absen_cols:
                        upd_a["idkelas"] = idkelas
                    if "tahun_ajaran" in absen_cols:
                        upd_a["tahun_ajaran"] = tahun_ajaran
                    supabase.table(TBL_ABSENSI_SISWA).update(upd_a).eq("kelas", old_kelas).execute()

                return {"ok": True, "message": f"Kelas '{kelas_baru}' berhasil diperbarui dan disinkronkan!"}
            else:
                supabase.table(TBL_KELAS).insert(row_kelas).execute()
                return {"ok": True, "message": f"Kelas baru '{kelas_baru}' ({idkelas}) berhasil dibuat!"}

        elif action == "hapusKelas":
            db_id = payload.get("id")
            old_res = supabase.table(TBL_KELAS).select("*").eq("id", db_id).limit(1).execute()
            old_kelas = old_res.data[0]["kelas"] if old_res.data else ""

            supabase.table(TBL_KELAS).delete().eq("id", db_id).execute()

            if old_kelas:
                siswa_cols = get_table_columns(TBL_SISWA)
                upd_s: Dict[str, Any] = {"kelas": ""}
                if "idkelas" in siswa_cols:
                    upd_s["idkelas"] = ""
                supabase.table(TBL_SISWA).update(upd_s).eq("kelas", old_kelas).execute()

            return {"ok": True, "message": f"Kelas '{old_kelas}' berhasil dihapus."}

        elif action == "aturAnggotaKelas":
            idkelas = str(payload.get("idkelas") or "").strip()
            kelas_nama = str(payload.get("kelas") or "").strip()
            tahun_ajaran = str(payload.get("tahun_ajaran") or get_tahun_ajaran_terakhir()).strip()
            siswa_ids: List[str] = [str(x).strip() for x in (payload.get("siswa_ids") or []) if str(x).strip()]

            if not kelas_nama:
                return {"ok": False, "message": "Nama kelas tidak valid."}

            siswa_cols = get_table_columns(TBL_SISWA)
            all_siswa_db = supabase.table(TBL_SISWA).select("*").limit(5000).execute().data or []
            selected_set = {x.lower() for x in siswa_ids}

            for s in all_siswa_db:
                sid = str(s.get("id_siswa") or s.get("nis") or s.get("id") or "").strip()
                cur_kelas = str(s.get("kelas") or "").strip()
                if cur_kelas.lower() == kelas_nama.lower() and sid.lower() not in selected_set:
                    upd: Dict[str, Any] = {"kelas": ""}
                    if "idkelas" in siswa_cols:
                        upd["idkelas"] = ""
                    supabase.table(TBL_SISWA).update(upd).eq("id", s["id"]).execute()

            existing_sids = {
                str(s.get("id_siswa") or s.get("nis") or s.get("id") or "").strip().lower(): s
                for s in all_siswa_db
            }
            semua_kandidat = {str(x["id"]).lower(): x for x in kumpulkan_semua_siswa()}

            for sid in siswa_ids:
                sid_low = sid.lower()
                if sid_low in existing_sids:
                    db_row = existing_sids[sid_low]
                    upd: Dict[str, Any] = {"kelas": kelas_nama}
                    if "idkelas" in siswa_cols:
                        upd["idkelas"] = idkelas
                    if "tahun_ajaran" in siswa_cols:
                        upd["tahun_ajaran"] = tahun_ajaran
                    supabase.table(TBL_SISWA).update(upd).eq("id", db_row["id"]).execute()
                elif sid_low in semua_kandidat:
                    kandidat = semua_kandidat[sid_low]
                    ins: Dict[str, Any] = {
                        "nama": kandidat["nama"],
                        "nis": kandidat.get("nis") or sid,
                        "kelas": kelas_nama,
                    }
                    if "id_siswa" in siswa_cols or not siswa_cols:
                        ins["id_siswa"] = sid
                    if "idkelas" in siswa_cols or not siswa_cols:
                        ins["idkelas"] = idkelas
                    if "tahun_ajaran" in siswa_cols or not siswa_cols:
                        ins["tahun_ajaran"] = tahun_ajaran
                    supabase.table(TBL_SISWA).insert(ins).execute()

            return {
                "ok": True,
                "message": f"Daftar anggota kelas '{kelas_nama}' ({len(siswa_ids)} siswa) berhasil diperbarui!"
            }

        # --------------------------------------------------
        # D. AUTENTIKASI (LOGIN PIN & FACE RECOGNITION)
        # --------------------------------------------------
        elif action == "login":
            identifier = str(payload.get("email") or payload.get("username") or "").strip().lower()
            pin = str(payload.get("pin") or payload.get("password") or "").strip()

            res = supabase.table(TBL_USERS).select("*").limit(5000).execute()
            users = res.data or []

            if len(users) == 0:
                return {"ok": False, "message": f"Tabel '{TBL_USERS}' di Supabase kosong (0 baris)."}

            matched = None
            email_found = False

            for u in users:
                u_low = {str(k).strip().lower(): v for k, v in u.items()}
                candidates = [
                    str(u_low.get("email") or "").strip().lower(),
                    str(u_low.get("user_code") or "").strip().lower(),
                    str(u_low.get("nama") or "").strip().lower(),
                    str(u_low.get("id") or "").strip().lower(),
                ]

                if identifier and identifier in candidates:
                    email_found = True
                    raw_pin = u_low.get("pin")
                    stored_pin = str(raw_pin if raw_pin is not None else "").strip()
                    if stored_pin.endswith(".0"):
                        stored_pin = stored_pin[:-2]

                    if stored_pin == pin or stored_pin == hash_pin(pin):
                        matched = u_low
                        break

            if not matched:
                if not email_found:
                    return {"ok": False, "message": f"Email '{identifier}' tidak ditemukan di tabel {TBL_USERS}."}
                return {"ok": False, "message": "Nomor PIN tidak sesuai!"}

            token = secrets.token_hex(24)
            return {
                "ok": True,
                "token": token,
                "id": matched.get("id") or "",
                "user_code": matched.get("user_code") or "",
                "nama": matched.get("nama") or "",
                "email": matched.get("email") or identifier,
                "role": matched.get("role") or "Guru",
                "id_terkait": matched.get("id_terkait") or "",
                "foto": matched.get("foto") or "",
            }

        elif action in ("getFaceDescriptors", "getFaces", "getAllFaceDescriptors"):
            res = supabase.table(TBL_USERS).select("*").limit(5000).execute()
            list_faces = []
            for u in (res.data or []):
                desc = u.get("face_descriptor") or u.get("faceDescriptor")
                if desc:
                    try:
                        parsed = json.loads(desc) if isinstance(desc, str) else desc
                        if isinstance(parsed, list) and len(parsed) > 0:
                            target_code = str(
                                u.get("id_terkait") or u.get("user_code") or u.get("id") or ""
                            ).strip()
                            list_faces.append({
                                "id": u.get("id"),
                                "user_code": target_code,
                                "nama": u.get("nama") or "",
                                "role": u.get("role") or "Guru",
                                "id_terkait": target_code,
                                "descriptor": parsed,
                                "faceDescriptor": parsed,
                                "face_descriptor": parsed,
                            })
                    except Exception:
                        pass
            return {"ok": True, "data": list_faces}

        # --------------------------------------------------
        # E. MANAJEMEN PENGGUNA & FACE ID
        # --------------------------------------------------
        elif action == "getUsers":
            res = supabase.table(TBL_USERS).select("*").order("nama").limit(5000).execute()
            users = []
            for u in (res.data or []):
                desc = u.get("face_descriptor") or u.get("faceDescriptor")
                has_face = bool(desc and len(str(desc)) > 10)
                users.append({
                    "id": u.get("id"),
                    "user_code": u.get("user_code") or u.get("id_terkait") or "",
                    "nama": u.get("nama"),
                    "email": u.get("email"),
                    "role": u.get("role"),
                    "id_terkait": u.get("id_terkait", ""),
                    "foto": u.get("foto", ""),
                    "hasFaceDescriptor": has_face,
                })
            return {"ok": True, "data": users}

        elif action == "simpanUser":
            uid = str(payload.get("id") or "").strip()
            user_cols = get_table_columns(TBL_USERS)
            row: Dict[str, Any] = {
                "nama": str(payload.get("nama") or "").strip(),
                "email": str(payload.get("email") or "").strip(),
                "role": str(payload.get("role") or "Guru").strip(),
                "id_terkait": str(payload.get("id_terkait") or "").strip(),
            }
            if payload.get("user_code") and "user_code" in user_cols:
                row["user_code"] = str(payload.get("user_code")).strip()
            if payload.get("foto"):
                row["foto"] = payload.get("foto")
            face_val = payload.get("faceDescriptor") or payload.get("face_descriptor")
            if face_val:
                row["face_descriptor"] = face_val if isinstance(face_val, str) else json.dumps(face_val)
            if payload.get("pin"):
                row["pin"] = str(payload.get("pin")).strip()

            if uid:
                supabase.table(TBL_USERS).update(row).eq("id", uid).execute()
                return {"ok": True, "message": "Data pengguna berhasil diperbarui!"}
            else:
                if "pin" not in row:
                    row["pin"] = "123456"
                supabase.table(TBL_USERS).insert(row).execute()
                return {"ok": True, "message": "Pengguna baru berhasil ditambahkan!"}

        elif action == "hapusUser":
            uid = str(payload.get("id") or "").strip()
            supabase.table(TBL_USERS).delete().eq("id", uid).execute()
            return {"ok": True, "message": "Pengguna berhasil dihapus!"}

        # --------------------------------------------------
        # F. DATA SISWA, GURU & KELAS (TERINTEGRASI binailmu_kelas)
        # --------------------------------------------------
        elif action == "getDaftarKelas":
            kelas_set = set()
            try:
                k_res = supabase.table(TBL_KELAS).select("kelas").execute()
                for r in (k_res.data or []):
                    if r.get("kelas"):
                        kelas_set.add(str(r["kelas"]).strip())
            except Exception:
                pass

            semua = kumpulkan_semua_siswa()
            for s in semua:
                if s.get("kelas"):
                    kelas_set.add(s["kelas"])

            return {"ok": True, "kelas": sorted(kelas_set)}

        elif action == "getSiswa":
            kelas = str(payload.get("kelas") or "").strip().lower()
            semua = kumpulkan_semua_siswa()
            if kelas:
                filtered = [s for s in semua if s.get("kelas", "").strip().lower() == kelas]
            else:
                filtered = semua
            filtered.sort(key=lambda x: (x["id"].lower(), x["nama"].lower()))
            return {"ok": True, "data": filtered}

        elif action == "getAbsensiSiswaPerHari":
            tgl = extract_date_only(payload.get("tanggal") or today_str())
            kelas_raw = str(payload.get("kelas") or "").strip()
            kelas_low = kelas_raw.lower()

            semua = kumpulkan_semua_siswa()
            if kelas_low:
                siswa_kelas = [s for s in semua if s.get("kelas", "").strip().lower() == kelas_low]
            else:
                siswa_kelas = semua
            siswa_kelas.sort(key=lambda x: (x["id"].lower(), x["nama"].lower()))

            res = supabase.table(TBL_ABSENSI_SISWA).select("*").order("id", desc=True).limit(5000).execute()
            status_map: Dict[str, str] = {}
            for r in (res.data or []):
                if get_row_date_wib(r) != tgl:
                    continue
                if kelas_low and str(r.get("kelas") or "").strip().lower() != kelas_low:
                    continue
                st_val = normalize_status_code(r.get("status"))
                for cand in (r.get("id_target"), r.get("id_siswa"), r.get("user_code"), r.get("nama")):
                    c_str = str(cand or "").strip().lower()
                    if c_str and c_str not in status_map:
                        status_map[c_str] = st_val

            hasil = []
            for s in siswa_kelas:
                sid = s["id"]
                st = status_map.get(sid.lower()) or status_map.get(s["nama"].lower()) or "A"
                hasil.append({
                    "id": sid,
                    "id_siswa": sid,
                    "id_target": sid,
                    "nama": s["nama"],
                    "kelas": s["kelas"] or kelas_raw,
                    "status": st,
                })

            return {"ok": True, "data": hasil}

        elif action == "simpanSiswa":
            sid = str(payload.get("id") or "").strip()
            kelas_val = str(payload.get("kelas") or "").strip()
            ta_default = get_tahun_ajaran_terakhir()
            info_kls = cari_info_kelas(kelas_val, ta_default)
            siswa_cols = get_table_columns(TBL_SISWA)

            row: Dict[str, Any] = {
                "nama": str(payload.get("nama") or "").strip(),
                "kelas": kelas_val,
                "nis": str(payload.get("nis") or "").strip(),
                "nama_ortu": str(payload.get("nama_ortu") or "").strip(),
                "no_wa": str(payload.get("no_wa") or "").strip(),
            }
            if "idkelas" in siswa_cols:
                row["idkelas"] = info_kls["idkelas"]
            if "tahun_ajaran" in siswa_cols:
                row["tahun_ajaran"] = info_kls["tahun_ajaran"]

            if sid:
                supabase.table(TBL_SISWA).update(row).eq("id", sid).execute()
            else:
                supabase.table(TBL_SISWA).insert(row).execute()
            return {"ok": True, "message": "Data siswa berhasil disimpan!"}

        elif action == "hapusSiswa":
            sid = str(payload.get("id") or "").strip()
            supabase.table(TBL_SISWA).delete().eq("id", sid).execute()
            return {"ok": True, "message": "Data siswa berhasil dihapus!"}

        # --------------------------------------------------
        # G. PENCATATAN ABSENSI (DEFAULT TAHUN AJARAN TERAKHIR)
        # --------------------------------------------------
        elif action in ("catatAbsensi", "simpanAbsensi", "absenMandiri"):
            tgl = extract_date_only(payload.get("tanggal") or today_str())
            jam = str(payload.get("jam") or time_str()).strip()
            tipe = str(payload.get("tipe") or "Siswa").strip()
            status = normalize_status_code(payload.get("status") or "H")
            target_id = str(
                payload.get("id_target") or payload.get("id_siswa") or payload.get("id_guru") or payload.get("id") or ""
            ).strip()
            nama = str(payload.get("nama") or "").strip()
            kelas = str(payload.get("kelas") or "").strip()
            keterangan = str(payload.get("keterangan") or payload.get("metode") or "").strip()
            ta_default = str(payload.get("tahun_ajaran") or get_tahun_ajaran_terakhir()).strip()

            is_guru = tipe.lower() in ("guru", "kepala sekolah", "staf") or target_id.upper().startswith("G")
            absen_table = TBL_ABSENSI_GURU if is_guru else TBL_ABSENSI_SISWA

            if not nama and target_id:
                u_lookup = supabase.table(TBL_USERS).select("*").limit(5000).execute().data or []
                for u in u_lookup:
                    if target_id.lower() in (
                        str(u.get("id") or "").lower(),
                        str(u.get("user_code") or "").lower(),
                        str(u.get("id_terkait") or "").lower(),
                    ):
                        nama = u.get("nama") or ""
                        break

            cols, id_col, jam_col = detect_table_schema(absen_table, is_guru)
            info_kls = cari_info_kelas(kelas, ta_default) if not is_guru else {"idkelas": "", "tahun_ajaran": ta_default}

            all_rows = supabase.table(absen_table).select("*").order("id", desc=True).limit(2000).execute().data or []
            matched_row_id = None
            for r in all_rows:
                if get_row_date_wib(r) != tgl:
                    continue
                cands = [
                    str(r.get("id_target") or "").strip().lower(),
                    str(r.get("id_guru") or "").strip().lower(),
                    str(r.get("id_siswa") or "").strip().lower(),
                    str(r.get("user_code") or "").strip().lower(),
                ]
                if (target_id and target_id.lower() in cands) or (nama and str(r.get("nama") or "").strip().lower() == nama.lower()):
                    matched_row_id = r.get("id")
                    break

            row: Dict[str, Any] = {
                "tanggal": tgl,
                jam_col: jam,
                id_col: target_id,
                "nama": nama,
                "status": status,
                "keterangan": keterangan,
            }
            if "id_target" in cols:
                row["id_target"] = target_id
            if is_guru and "id_guru" in cols:
                row["id_guru"] = target_id
            if not is_guru and "id_siswa" in cols:
                row["id_siswa"] = target_id

            if not is_guru and (not cols or "kelas" in cols):
                row["kelas"] = kelas
            if not is_guru and "idkelas" in cols:
                row["idkelas"] = info_kls["idkelas"]
            if "tahun_ajaran" in cols:
                row["tahun_ajaran"] = info_kls["tahun_ajaran"] or ta_default

            if matched_row_id is not None:
                supabase.table(absen_table).update(row).eq("id", matched_row_id).execute()
            else:
                supabase.table(absen_table).insert(row).execute()

            return {
                "ok": True,
                "message": f"Presensi {nama or target_id} tercatat ({status}) pukul {jam} [TA {ta_default}]"
            }

        elif action in ("simpanAbsensiMassal", "simpanAbsensiSiswaPerHari", "simpanAbsensiKelas", "updateAbsensiSiswa"):
            tgl = extract_date_only(payload.get("tanggal") or today_str())
            jam = str(payload.get("jam") or time_str()).strip()
            kelas_default = str(payload.get("kelas") or "").strip()
            ta_default = str(payload.get("tahun_ajaran") or get_tahun_ajaran_terakhir()).strip()
            items: List[Dict[str, Any]] = payload.get("data") or payload.get("absensi") or payload.get("siswa") or []
            cols, id_col, jam_col = detect_table_schema(TBL_ABSENSI_SISWA, False)

            existing_all = supabase.table(TBL_ABSENSI_SISWA).select("*").order("id", desc=True).limit(2000).execute().data or []

            for item in items:
                target_id = str(item.get("id") or item.get("id_target") or item.get("id_siswa") or "").strip()
                kls_item = str(item.get("kelas") or kelas_default).strip()
                info_kls = cari_info_kelas(kls_item, ta_default)

                matched_row_id = None
                for r in existing_all:
                    r_id = str(r.get(id_col) or r.get("id_target") or r.get("id_siswa") or "").strip()
                    if r_id.lower() == target_id.lower() and get_row_date_wib(r) == tgl:
                        matched_row_id = r.get("id")
                        break

                row: Dict[str, Any] = {
                    "tanggal": tgl,
                    jam_col: jam,
                    id_col: target_id,
                    "nama": item.get("nama", ""),
                    "status": normalize_status_code(item.get("status", "H")),
                    "keterangan": item.get("keterangan", "Input Guru"),
                }
                if "id_target" in cols:
                    row["id_target"] = target_id
                if "id_siswa" in cols:
                    row["id_siswa"] = target_id
                if not cols or "kelas" in cols:
                    row["kelas"] = kls_item
                if "idkelas" in cols:
                    row["idkelas"] = info_kls["idkelas"]
                if "tahun_ajaran" in cols:
                    row["tahun_ajaran"] = info_kls["tahun_ajaran"] or ta_default

                if matched_row_id is not None:
                    supabase.table(TBL_ABSENSI_SISWA).update(row).eq("id", matched_row_id).execute()
                else:
                    supabase.table(TBL_ABSENSI_SISWA).insert(row).execute()

            return {
                "ok": True,
                "message": f"Berhasil menyimpan {len(items)} data absensi kelas (Tahun Ajaran {ta_default})!"
            }

        # --------------------------------------------------
        # H. REKAPAN & DASHBOARD (ORANG TUA, GURU, KEPSEK)
        # --------------------------------------------------
        elif action in ("getAbsensiHarian", "getAbsensiGuru", "getAbsensiGuruPerHari"):
            tgl = extract_date_only(payload.get("tanggal") or today_str())
            tipe = "Guru" if action in ("getAbsensiGuru", "getAbsensiGuruPerHari") else str(payload.get("tipe") or "Siswa").strip()
            kelas = str(payload.get("kelas") or "").strip().lower()

            absen_table = TBL_ABSENSI_GURU if tipe.lower() == "guru" else TBL_ABSENSI_SISWA
            res = supabase.table(absen_table).select("*").order("id", desc=True).limit(5000).execute()

            nama_to_code: Dict[str, str] = {}
            if tipe.lower() == "guru":
                u_rows = supabase.table(TBL_USERS).select("*").limit(5000).execute().data or []
                for u in u_rows:
                    u_nama = str(u.get("nama") or "").strip().lower()
                    u_code = str(u.get("id_terkait") or u.get("user_code") or "").strip()
                    if u_nama and u_code:
                        nama_to_code[u_nama] = u_code

            normalized = []
            for r in (res.data or []):
                row_tgl = get_row_date_wib(r)
                if row_tgl != tgl:
                    continue
                if tipe.lower() != "guru" and kelas:
                    if str(r.get("kelas") or "").strip().lower() != kelas:
                        continue
                item = dict(r)
                item["tanggal"] = row_tgl
                item["status"] = normalize_status_code(r.get("status"))

                best_id = ""
                for cand in (r.get("id_target"), r.get("id_guru"), r.get("id_siswa"), r.get("user_code")):
                    val = str(cand or "").strip()
                    if val:
                        best_id = val
                        break
                if not best_id:
                    r_nama = str(r.get("nama") or "").strip().lower()
                    best_id = nama_to_code.get(r_nama, "")

                item["id_target"] = best_id
                item["id_guru"] = best_id
                item["id_siswa"] = best_id
                normalized.append(item)

            return {"ok": True, "data": normalized}

        elif action == "getAbsensiOrtu":
            tgl_mulai = str(payload.get("tgl_mulai") or "").strip()
            tgl_selesai = str(payload.get("tgl_selesai") or "").strip()
            id_terkait = str(payload.get("id_terkait") or "").strip()
            nama_ortu = str(payload.get("nama_ortu") or "").strip()

            siswa_row = None
            try:
                if id_terkait:
                    s_res = supabase.table(TBL_SISWA).select("*").eq("id", id_terkait).limit(1).execute()
                    if s_res.data:
                        siswa_row = s_res.data[0]
                if not siswa_row and nama_ortu:
                    s_res = supabase.table(TBL_SISWA).select("*").ilike("nama_ortu", f"%{nama_ortu}%").limit(1).execute()
                    if s_res.data:
                        siswa_row = s_res.data[0]
            except Exception:
                pass

            target_siswa_id = str(siswa_row["id"]) if siswa_row else id_terkait
            if not target_siswa_id:
                return {"ok": False, "message": "Data ananda tidak ditemukan untuk akun orang tua ini."}

            _, id_col, _ = detect_table_schema(TBL_ABSENSI_SISWA, False)
            q = (
                supabase.table(TBL_ABSENSI_SISWA)
                .select("*")
                .eq(id_col, target_siswa_id)
                .order("tanggal", desc=True)
            )
            if tgl_mulai:
                q = q.gte("tanggal", tgl_mulai)
            if tgl_selesai:
                q = q.lte("tanggal", tgl_selesai)
            logs = q.execute().data or []

            return {
                "ok": True,
                "nama_siswa": (siswa_row.get("nama") if siswa_row else (logs[0].get("nama") if logs else "-")),
                "kelas": (siswa_row.get("kelas") if siswa_row else (logs[0].get("kelas") if logs else "-")),
                "data": logs,
            }

        elif action == "getRekapAbsensiKelas":
            tipe = str(payload.get("tipe") or "Siswa").strip()
            tgl_mulai = str(payload.get("tgl_mulai") or "").strip()
            tgl_selesai = str(payload.get("tgl_selesai") or "").strip()
            kelas = str(payload.get("kelas") or "").strip()

            is_guru = tipe.lower() == "guru"
            absen_table = TBL_ABSENSI_GURU if is_guru else TBL_ABSENSI_SISWA

            q = supabase.table(absen_table).select("*").order("id", desc=True).limit(5000)
            if tgl_mulai:
                q = q.gte("tanggal", tgl_mulai)
            if tgl_selesai:
                q = q.lte("tanggal", tgl_selesai)
            if not is_guru and kelas:
                q = q.eq("kelas", kelas)

            logs = q.execute().data or []
            if not logs:
                return {"ok": True, "data": []}

            tanggal_list = sorted({extract_date_only(r["tanggal"]) for r in logs if r.get("tanggal")})
            grouped: Dict[str, Dict[str, Any]] = {}
            for r in logs:
                raw_id = r.get("id_target") or r.get("id_guru") or r.get("id_siswa") or r.get("user_code") or r.get("nama") or ""
                key = str(raw_id)
                t_key = extract_date_only(r.get("tanggal"))
                if key not in grouped:
                    grouped[key] = {
                        "ID": str(raw_id) if raw_id else "-",
                        "Nama": r.get("nama", "-"),
                        "Kelas": "Guru" if is_guru else r.get("kelas", "-"),
                    }
                    for t in tanggal_list:
                        grouped[key][t] = "-"
                if t_key:
                    grouped[key][t_key] = normalize_status_code(r.get("status", "H"))

            return {"ok": True, "data": list(grouped.values())}

        # --------------------------------------------------
        # I. KALENDER AKADEMIK & KBM
        # --------------------------------------------------
        elif action == "getKalender":
            res = safe_select(TBL_KALENDER, "kalender")
            return {"ok": True, "data": res.data or []}

        elif action == "simpanKalender":
            tgl = str(payload.get("tanggal") or "").strip()
            status = str(payload.get("status") or "Belajar").strip()
            ket = str(payload.get("keterangan") or "").strip()
            target_tbl = TBL_KALENDER
            try:
                supabase.table(TBL_KALENDER).select("tanggal").limit(1).execute()
            except Exception:
                target_tbl = "kalender"

            if status == "Belajar":
                supabase.table(target_tbl).delete().eq("tanggal", tgl).execute()
            else:
                supabase.table(target_tbl).upsert({"tanggal": tgl, "status": status, "keterangan": ket}).execute()
            return {"ok": True, "message": "Kalender akademik berhasil diperbarui!"}

        return {"ok": False, "message": f"Action '{action}' tidak dikenali oleh server."}

    except Exception as e:
        return {"ok": False, "message": f"Server error: {str(e)}"}


# ==========================================================
# 5. PENYAJI HALAMAN WEB STATIS DARI FOLDER public/
# ==========================================================
@app.get("/", response_class=HTMLResponse)
async def serve_root():
    index_file = PUBLIC_DIR / "index.html"
    if not index_file.exists():
        index_file = BASE_DIR / "index.html"
    if index_file.exists():
        return HTMLResponse(content=index_file.read_text(encoding="utf-8"), status_code=200)
    return HTMLResponse(content="<h1>File index.html tidak ditemukan.</h1>", status_code=404)


@app.get("/{file_path:path}")
async def serve_static_files(file_path: str):
    if file_path.startswith("api/") or file_path in ("requirements.txt", "vercel.json", ".env"):
        raise HTTPException(status_code=404, detail="Not Found")

    target_public = (PUBLIC_DIR / file_path).resolve()
    if str(target_public).startswith(str(PUBLIC_DIR)) and target_public.is_file():
        if target_public.suffix.lower() == ".html":
            return HTMLResponse(content=target_public.read_text(encoding="utf-8"), status_code=200)
        return FileResponse(path=target_public)

    target_root = (BASE_DIR / file_path).resolve()
    if str(target_root).startswith(str(BASE_DIR)) and target_root.is_file():
        if target_root.suffix.lower() == ".html":
            return HTMLResponse(content=target_root.read_text(encoding="utf-8"), status_code=200)
        return FileResponse(path=target_root)

    raise HTTPException(status_code=404, detail="Halaman tidak ditemukan")
