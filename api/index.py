import os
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
    """Membaca dari tabel berawalan binailmu_, fallback ke nama umum jika belum ada."""
    try:
        return supabase.table(primary_table).select("*").execute()
    except Exception:
        return supabase.table(fallback_table).select("*").execute()


def extract_date_only(raw_tgl: Any) -> str:
    """Mengambil YYYY-MM-DD baik dari string '2026-12-10' maupun timestamp '2026-12-01T22:22:09+00:00'."""
    s = str(raw_tgl or "").strip()
    if len(s) >= 10:
        return s[:10]
    return s


def detect_table_schema(table_name: str, is_guru: bool):
    """Mendeteksi nama kolom ID dan jam pada tabel absensi Supabase."""
    try:
        sample_res = supabase.table(table_name).select("*").limit(1).execute()
        cols = set(sample_res.data[0].keys()) if sample_res.data else set()
    except Exception:
        cols = set()

    id_col = "id_target"
    if cols:
        if "id_target" in cols:
            id_col = "id_target"
        elif is_guru and "id_guru" in cols:
            id_col = "id_guru"
        elif not is_guru and "id_siswa" in cols:
            id_col = "id_siswa"
        elif "user_code" in cols:
            id_col = "user_code"

    jam_col = "jam_masuk" if ("jam_masuk" in cols and "jam" not in cols) else "jam"
    return cols, id_col, jam_col


def kumpulkan_semua_siswa():
    """Menggabungkan daftar siswa dari master tabel, binailmu_users, dan riwayat binailmu_absensi_siswa."""
    semua: List[Dict[str, str]] = []
    seen_keys = set()

    # 1. Cek tabel master siswa jika tersedia
    for tbl_candidate in (TBL_SISWA, "binailmu_master_siswa", "binailmu_data_siswa", "siswa"):
        try:
            res = supabase.table(tbl_candidate).select("*").execute()
            for r in (res.data or []):
                r_low = {str(k).strip().lower(): v for k, v in r.items()}
                sid = str(
                    r_low.get("id_siswa")
                    or r_low.get("nis")
                    or r_low.get("user_code")
                    or r_low.get("id")
                    or ""
                ).strip()
                nama = str(r_low.get("nama") or r_low.get("nama_siswa") or r_low.get("nama_lengkap") or "").strip()
                kelas = str(r_low.get("kelas") or r_low.get("rombel") or "").strip()
                key = f"{kelas.lower()}_{(sid or nama).lower()}"
                if nama and key not in seen_keys:
                    seen_keys.add(key)
                    semua.append({
                        "id": sid or nama,
                        "nama": nama,
                        "kelas": kelas,
                        "nis": str(r_low.get("nis") or sid).strip(),
                        "nama_ortu": str(r_low.get("nama_ortu") or "").strip(),
                        "no_wa": str(r_low.get("no_wa") or "").strip(),
                    })
        except Exception:
            pass

    # 2. Cek tabel binailmu_users untuk akun dengan role Siswa / Murid
    try:
        u_res = supabase.table(TBL_USERS).select("*").execute()
        for u in (u_res.data or []):
            u_low = {str(k).strip().lower(): v for k, v in u.items()}
            role_str = str(u_low.get("role") or "").strip().lower()
            if "siswa" in role_str or "murid" in role_str:
                sid = str(u_low.get("user_code") or u_low.get("id_siswa") or u_low.get("id") or "").strip()
                nama = str(u_low.get("nama") or "").strip()
                kelas = str(u_low.get("kelas") or u_low.get("id_terkait") or "").strip()
                key = f"{kelas.lower()}_{(sid or nama).lower()}"
                if nama and key not in seen_keys:
                    seen_keys.add(key)
                    semua.append({
                        "id": sid,
                        "nama": nama,
                        "kelas": kelas,
                        "nis": sid,
                        "nama_ortu": "",
                        "no_wa": "",
                    })
    except Exception:
        pass

    # 3. Selalu gabungkan daftar unik siswa dari binailmu_absensi_siswa
    try:
        a_res = supabase.table(TBL_ABSENSI_SISWA).select("*").execute()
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
            key = f"{kelas.lower()}_{(sid or nama).lower()}"
            if nama and key not in seen_keys:
                seen_keys.add(key)
                semua.append({
                    "id": sid or nama,
                    "nama": nama,
                    "kelas": kelas,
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
        "tabel_aktif": [TBL_USERS, TBL_ABSENSI_SISWA, TBL_ABSENSI_GURU],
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
        # B. AUTENTIKASI (LOGIN PIN & FACE RECOGNITION)
        # --------------------------------------------------
        elif action == "login":
            identifier = str(payload.get("email") or payload.get("username") or "").strip().lower()
            pin = str(payload.get("pin") or payload.get("password") or "").strip()

            res = supabase.table(TBL_USERS).select("*").execute()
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

        elif action == "getFaceDescriptors":
            res = supabase.table(TBL_USERS).select("id, user_code, nama, role, id_terkait, face_descriptor").execute()
            list_faces = []
            for u in (res.data or []):
                desc = u.get("face_descriptor")
                if desc:
                    try:
                        parsed = json.loads(desc) if isinstance(desc, str) else desc
                        if isinstance(parsed, list) and len(parsed) > 0:
                            list_faces.append({
                                "id": u.get("id"),
                                "user_code": u.get("user_code", ""),
                                "nama": u.get("nama"),
                                "role": u.get("role"),
                                "id_terkait": u.get("id_terkait") or u.get("user_code") or str(u.get("id")),
                                "descriptor": parsed,
                            })
                    except Exception:
                        pass
            return {"ok": True, "data": list_faces}

        # --------------------------------------------------
        # C. MANAJEMEN PENGGUNA & FACE ID
        # --------------------------------------------------
        elif action == "getUsers":
            res = supabase.table(TBL_USERS).select("*").order("nama").execute()
            users = []
            for u in (res.data or []):
                desc = u.get("face_descriptor")
                has_face = bool(desc and len(str(desc)) > 10)
                users.append({
                    "id": u.get("id"),
                    "user_code": u.get("user_code", ""),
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
            row: Dict[str, Any] = {
                "nama": str(payload.get("nama") or "").strip(),
                "email": str(payload.get("email") or "").strip(),
                "role": str(payload.get("role") or "Guru").strip(),
                "id_terkait": str(payload.get("id_terkait") or "").strip(),
            }
            if payload.get("user_code"):
                row["user_code"] = str(payload.get("user_code")).strip()
            if payload.get("foto"):
                row["foto"] = payload.get("foto")
            if payload.get("faceDescriptor"):
                row["face_descriptor"] = payload.get("faceDescriptor")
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
        # D. DATA SISWA, GURU & KELAS
        # --------------------------------------------------
        elif action == "getDaftarKelas":
            semua = kumpulkan_semua_siswa()
            kelas_set = sorted({s["kelas"] for s in semua if s.get("kelas")})
            return {"ok": True, "kelas": kelas_set}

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

            res = supabase.table(TBL_ABSENSI_SISWA).select("*").execute()
            status_map: Dict[str, str] = {}
            for r in (res.data or []):
                if extract_date_only(r.get("tanggal")) != tgl:
                    continue
                if kelas_low and str(r.get("kelas") or "").strip().lower() != kelas_low:
                    continue
                sid = str(
                    r.get("id_target")
                    or r.get("id_siswa")
                    or r.get("user_code")
                    or r.get("nama")
                    or ""
                ).strip().lower()
                if sid:
                    status_map[sid] = str(r.get("status") or "H").strip().upper()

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
            row = {
                "nama": str(payload.get("nama") or "").strip(),
                "kelas": str(payload.get("kelas") or "").strip(),
                "nis": str(payload.get("nis") or "").strip(),
                "nama_ortu": str(payload.get("nama_ortu") or "").strip(),
                "no_wa": str(payload.get("no_wa") or "").strip(),
            }
            target_tbl = TBL_SISWA
            try:
                supabase.table(TBL_SISWA).select("id").limit(1).execute()
            except Exception:
                target_tbl = "siswa"

            if sid:
                supabase.table(target_tbl).update(row).eq("id", sid).execute()
            else:
                supabase.table(target_tbl).insert(row).execute()
            return {"ok": True, "message": "Data siswa berhasil disimpan!"}

        elif action == "hapusSiswa":
            sid = str(payload.get("id") or "").strip()
            try:
                supabase.table(TBL_SISWA).delete().eq("id", sid).execute()
            except Exception:
                supabase.table("siswa").delete().eq("id", sid).execute()
            return {"ok": True, "message": "Data siswa berhasil dihapus!"}

        # --------------------------------------------------
        # E. PENCATATAN ABSENSI (QR / FACE / MANUAL)
        # --------------------------------------------------
        elif action in ("catatAbsensi", "simpanAbsensi", "absenMandiri"):
            tgl = extract_date_only(payload.get("tanggal") or today_str())
            jam = str(payload.get("jam") or time_str()).strip()
            tipe = str(payload.get("tipe") or "Siswa").strip()
            status = str(payload.get("status") or "H").strip()
            target_id = str(
                payload.get("id_target") or payload.get("id_siswa") or payload.get("id_guru") or payload.get("id") or ""
            ).strip()
            nama = str(payload.get("nama") or "").strip()
            kelas = str(payload.get("kelas") or "").strip()
            keterangan = str(payload.get("keterangan") or payload.get("metode") or "").strip()

            is_guru = tipe.lower() in ("guru", "kepala sekolah", "staf") or target_id.upper().startswith("G")
            absen_table = TBL_ABSENSI_GURU if is_guru else TBL_ABSENSI_SISWA

            if not nama and target_id:
                u_lookup = supabase.table(TBL_USERS).select("nama, role, id_terkait, user_code").execute().data or []
                for u in u_lookup:
                    if target_id.lower() in (
                        str(u.get("id") or "").lower(),
                        str(u.get("user_code") or "").lower(),
                        str(u.get("id_terkait") or "").lower(),
                    ):
                        nama = u.get("nama") or ""
                        break

            cols, id_col, jam_col = detect_table_schema(absen_table, is_guru)

            all_rows = supabase.table(absen_table).select("*").eq(id_col, target_id).execute().data or []
            matched_row_id = None
            for r in all_rows:
                if extract_date_only(r.get("tanggal")) == tgl:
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
            if not is_guru and (not cols or "kelas" in cols):
                row["kelas"] = kelas

            if matched_row_id is not None:
                supabase.table(absen_table).update(row).eq("id", matched_row_id).execute()
            else:
                supabase.table(absen_table).insert(row).execute()

            return {"ok": True, "message": f"Presensi {nama or target_id} tercatat ({status}) pukul {jam}"}

        elif action in ("simpanAbsensiMassal", "simpanAbsensiSiswaPerHari", "simpanAbsensiKelas", "updateAbsensiSiswa"):
            tgl = extract_date_only(payload.get("tanggal") or today_str())
            jam = str(payload.get("jam") or time_str()).strip()
            kelas_default = str(payload.get("kelas") or "").strip()
            items: List[Dict[str, Any]] = payload.get("data") or payload.get("absensi") or payload.get("siswa") or []
            cols, id_col, jam_col = detect_table_schema(TBL_ABSENSI_SISWA, False)

            existing_all = supabase.table(TBL_ABSENSI_SISWA).select("*").execute().data or []

            for item in items:
                target_id = str(item.get("id") or item.get("id_target") or item.get("id_siswa") or "").strip()
                matched_row_id = None
                for r in existing_all:
                    r_id = str(r.get(id_col) or r.get("id_target") or r.get("id_siswa") or "").strip()
                    if r_id.lower() == target_id.lower() and extract_date_only(r.get("tanggal")) == tgl:
                        matched_row_id = r.get("id")
                        break

                row: Dict[str, Any] = {
                    "tanggal": tgl,
                    jam_col: jam,
                    id_col: target_id,
                    "nama": item.get("nama", ""),
                    "status": item.get("status", "H"),
                    "keterangan": item.get("keterangan", "Input Guru"),
                }
                if not cols or "kelas" in cols:
                    row["kelas"] = item.get("kelas") or kelas_default

                if matched_row_id is not None:
                    supabase.table(TBL_ABSENSI_SISWA).update(row).eq("id", matched_row_id).execute()
                else:
                    supabase.table(TBL_ABSENSI_SISWA).insert(row).execute()
            return {"ok": True, "message": f"Berhasil menyimpan {len(items)} data absensi kelas!"}

        # --------------------------------------------------
        # F. REKAPAN & DASHBOARD (ORANG TUA, GURU, KEPSEK)
        # --------------------------------------------------
        elif action == "getAbsensiHarian":
            tgl = extract_date_only(payload.get("tanggal") or today_str())
            tipe = str(payload.get("tipe") or "Siswa").strip()
            kelas = str(payload.get("kelas") or "").strip().lower()

            absen_table = TBL_ABSENSI_GURU if tipe.lower() == "guru" else TBL_ABSENSI_SISWA
            res = supabase.table(absen_table).select("*").execute()

            normalized = []
            for r in (res.data or []):
                if extract_date_only(r.get("tanggal")) != tgl:
                    continue
                if tipe.lower() != "guru" and kelas:
                    if str(r.get("kelas") or "").strip().lower() != kelas:
                        continue
                item = dict(r)
                item["id_target"] = (
                    r.get("id_target")
                    or r.get("id_guru")
                    or r.get("id_siswa")
                    or r.get("user_code")
                    or str(r.get("id") or "")
                )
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

            q = supabase.table(absen_table).select("*").order("tanggal")
            if tgl_mulai:
                q = q.gte("tanggal", tgl_mulai)
            if tgl_selesai:
                q = q.lte("tanggal", tgl_selesai)
            if not is_guru and kelas:
                q = q.eq("kelas", kelas)

            logs = q.execute().data or []
            if not logs:
                return {"ok": True, "data": []}

            tanggal_list = sorted({r["tanggal"] for r in logs if r.get("tanggal")})
            grouped: Dict[str, Dict[str, Any]] = {}
            for r in logs:
                raw_id = r.get("id_target") or r.get("id_guru") or r.get("id_siswa") or r.get("user_code") or r.get("nama") or ""
                key = str(raw_id)
                if key not in grouped:
                    grouped[key] = {
                        "ID": str(raw_id) if raw_id else "-",
                        "Nama": r.get("nama", "-"),
                        "Kelas": "Guru" if is_guru else r.get("kelas", "-"),
                    }
                    for t in tanggal_list:
                        grouped[key][t] = "-"
                grouped[key][r["tanggal"]] = r.get("status", "H")

            return {"ok": True, "data": list(grouped.values())}

        # --------------------------------------------------
        # G. KALENDER AKADEMIK & KBM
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
