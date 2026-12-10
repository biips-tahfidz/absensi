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
# 2. KONEKSI SUPABASE & WAKTU WIB
# ==========================================================
SUPABASE_URL = os.environ.get("SUPABASE_URL", "").strip()
SUPABASE_KEY = os.environ.get("SUPABASE_KEY", "").strip()
WIB = timezone(timedelta(hours=7))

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
            supabase.table("pengaturan").upsert(row).execute()
            return {"ok": True, "message": "Pengaturan sekolah berhasil disimpan!"}

        # --------------------------------------------------
        # B. AUTENTIKASI (LOGIN PIN & FACE RECOGNITION)
        # --------------------------------------------------
        elif action == "login":
            identifier = str(payload.get("email") or payload.get("username") or "").strip().lower()
            pin = str(payload.get("pin") or payload.get("password") or "").strip()

            res = supabase.table("users").select("*").execute()
            users = res.data or []

            if len(users) == 0:
                return {"ok": False, "message": "Tabel 'users' di Supabase kosong (0 baris)."}

            matched = None
            email_found = False
            sample_cols = list(users[0].keys())

            for u in users:
                u_low = {str(k).strip().lower(): v for k, v in u.items()}
                candidates = [
                    str(u_low.get("email") or "").strip().lower(),
                    str(u_low.get("username") or "").strip().lower(),
                    str(u_low.get("nama") or "").strip().lower(),
                    str(u_low.get("name") or "").strip().lower(),
                    str(u_low.get("id") or "").strip().lower(),
                    str(u_low.get("id_user") or "").strip().lower(),
                ]

                if identifier and identifier in candidates:
                    email_found = True
                    raw_pin = (
                        u_low.get("pin")
                        if u_low.get("pin") is not None
                        else u_low.get("password")
                        if u_low.get("password") is not None
                        else u_low.get("pin_hash")
                        if u_low.get("pin_hash") is not None
                        else u_low.get("kode_pin")
                    )
                    stored_pin = str(raw_pin if raw_pin is not None else "").strip()
                    if stored_pin.endswith(".0"):
                        stored_pin = stored_pin[:-2]

                    if stored_pin == pin or stored_pin == hash_pin(pin):
                        matched = u_low
                        break

            if not matched:
                if not email_found:
                    return {
                        "ok": False,
                        "message": f"Email '{identifier}' tidak ditemukan di {len(users)} baris tabel users. Kolom terbaca: {sample_cols}",
                    }
                return {
                    "ok": False,
                    "message": f"Email '{identifier}' ditemukan, tetapi PIN tidak cocok! Periksa kolom PIN di Supabase (kolom: {sample_cols}).",
                }

            token = secrets.token_hex(24)
            return {
                "ok": True,
                "token": token,
                "id": matched.get("id") or matched.get("id_user") or "",
                "nama": matched.get("nama") or matched.get("name") or "",
                "email": matched.get("email") or matched.get("username") or identifier,
                "role": matched.get("role") or matched.get("jabatan") or "Guru",
                "id_terkait": matched.get("id_terkait") or "",
                "foto": matched.get("foto") or "",
            }

        elif action == "getFaceDescriptors":
            res = supabase.table("users").select("id, nama, role, id_terkait, face_descriptor").execute()
            list_faces = []
            for u in (res.data or []):
                desc = u.get("face_descriptor")
                if desc:
                    try:
                        parsed = json.loads(desc) if isinstance(desc, str) else desc
                        if isinstance(parsed, list) and len(parsed) > 0:
                            list_faces.append({
                                "id": u.get("id"),
                                "nama": u.get("nama"),
                                "role": u.get("role"),
                                "id_terkait": u.get("id_terkait", ""),
                                "descriptor": parsed,
                            })
                    except Exception:
                        pass
            return {"ok": True, "data": list_faces}

        # --------------------------------------------------
        # C. MANAJEMEN PENGGUNA & FACE ID
        # --------------------------------------------------
        elif action == "getUsers":
            res = supabase.table("users").select("*").order("nama").execute()
            users = []
            for u in (res.data or []):
                desc = u.get("face_descriptor")
                has_face = bool(desc and len(str(desc)) > 10)
                users.append({
                    "id": u.get("id"),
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
            if payload.get("foto"):
                row["foto"] = payload.get("foto")
            if payload.get("faceDescriptor"):
                row["face_descriptor"] = payload.get("faceDescriptor")
            if payload.get("pin"):
                row["pin"] = str(payload.get("pin")).strip()

            if uid:
                supabase.table("users").update(row).eq("id", uid).execute()
                return {"ok": True, "message": "Data pengguna berhasil diperbarui!"}
            else:
                if "pin" not in row:
                    row["pin"] = "1234"
                supabase.table("users").insert(row).execute()
                return {"ok": True, "message": "Pengguna baru berhasil ditambahkan!"}

        elif action == "hapusUser":
            uid = str(payload.get("id") or "").strip()
            supabase.table("users").delete().eq("id", uid).execute()
            return {"ok": True, "message": "Pengguna berhasil dihapus!"}

        # --------------------------------------------------
        # D. DATA SISWA, GURU & KELAS
        # --------------------------------------------------
        elif action == "getDaftarKelas":
            res = supabase.table("siswa").select("kelas").execute()
            kelas_set = sorted({str(r["kelas"]).strip() for r in (res.data or []) if r.get("kelas")})
            return {"ok": True, "kelas": kelas_set}

        elif action == "getSiswa":
            kelas = str(payload.get("kelas") or "").strip()
            q = supabase.table("siswa").select("*").order("nama")
            if kelas:
                q = q.eq("kelas", kelas)
            res = q.execute()
            return {"ok": True, "data": res.data or []}

        elif action == "simpanSiswa":
            sid = str(payload.get("id") or "").strip()
            row = {
                "nama": str(payload.get("nama") or "").strip(),
                "kelas": str(payload.get("kelas") or "").strip(),
                "nis": str(payload.get("nis") or "").strip(),
                "nama_ortu": str(payload.get("nama_ortu") or "").strip(),
                "no_wa": str(payload.get("no_wa") or "").strip(),
            }
            if sid:
                supabase.table("siswa").update(row).eq("id", sid).execute()
            else:
                supabase.table("siswa").insert(row).execute()
            return {"ok": True, "message": "Data siswa berhasil disimpan!"}

        elif action == "hapusSiswa":
            sid = str(payload.get("id") or "").strip()
            supabase.table("siswa").delete().eq("id", sid).execute()
            return {"ok": True, "message": "Data siswa berhasil dihapus!"}

        # --------------------------------------------------
        # E. PENCATATAN ABSENSI (QR / FACE / MANUAL)
        # --------------------------------------------------
        elif action in ("catatAbsensi", "simpanAbsensi", "absenMandiri"):
            tgl = str(payload.get("tanggal") or today_str()).strip()
            jam = str(payload.get("jam") or time_str()).strip()
            tipe = str(payload.get("tipe") or "Siswa").strip()
            status = str(payload.get("status") or "H").strip()
            target_id = str(payload.get("id_target") or payload.get("id_siswa") or payload.get("id_guru") or payload.get("id") or "").strip()
            nama = str(payload.get("nama") or "").strip()
            kelas = str(payload.get("kelas") or "").strip()
            keterangan = str(payload.get("keterangan") or payload.get("metode") or "").strip()

            existing = (
                supabase.table("absensi")
                .select("id")
                .eq("tanggal", tgl)
                .eq("tipe", tipe)
                .eq("id_target", target_id)
                .execute()
            )
            row = {
                "tanggal": tgl,
                "jam": jam,
                "tipe": tipe,
                "id_target": target_id,
                "nama": nama,
                "kelas": kelas,
                "status": status,
                "keterangan": keterangan,
            }
            if existing.data:
                supabase.table("absensi").update(row).eq("id", existing.data[0]["id"]).execute()
            else:
                supabase.table("absensi").insert(row).execute()

            return {"ok": True, "message": f"Presensi {nama or target_id} tercatat ({status}) pukul {jam}"}

        elif action == "simpanAbsensiMassal":
            tgl = str(payload.get("tanggal") or today_str()).strip()
            jam = str(payload.get("jam") or time_str()).strip()
            items: List[Dict[str, Any]] = payload.get("data") or []
            for item in items:
                target_id = str(item.get("id") or item.get("id_target") or "").strip()
                existing = (
                    supabase.table("absensi")
                    .select("id")
                    .eq("tanggal", tgl)
                    .eq("tipe", "Siswa")
                    .eq("id_target", target_id)
                    .execute()
                )
                row = {
                    "tanggal": tgl,
                    "jam": jam,
                    "tipe": "Siswa",
                    "id_target": target_id,
                    "nama": item.get("nama", ""),
                    "kelas": item.get("kelas", ""),
                    "status": item.get("status", "H"),
                    "keterangan": item.get("keterangan", "Input Guru"),
                }
                if existing.data:
                    supabase.table("absensi").update(row).eq("id", existing.data[0]["id"]).execute()
                else:
                    supabase.table("absensi").insert(row).execute()
            return {"ok": True, "message": f"Berhasil menyimpan {len(items)} data absensi kelas!"}

        # --------------------------------------------------
        # F. REKAPAN & DASHBOARD (ORANG TUA, GURU, KEPSEK)
        # --------------------------------------------------
        elif action == "getAbsensiHarian":
            tgl = str(payload.get("tanggal") or today_str()).strip()
            tipe = str(payload.get("tipe") or "").strip()
            kelas = str(payload.get("kelas") or "").strip()
            q = supabase.table("absensi").select("*").eq("tanggal", tgl)
            if tipe:
                q = q.eq("tipe", tipe)
            if kelas:
                q = q.eq("kelas", kelas)
            res = q.execute()
            return {"ok": True, "data": res.data or []}

        elif action == "getAbsensiOrtu":
            tgl_mulai = str(payload.get("tgl_mulai") or "").strip()
            tgl_selesai = str(payload.get("tgl_selesai") or "").strip()
            id_terkait = str(payload.get("id_terkait") or "").strip()
            nama_ortu = str(payload.get("nama_ortu") or "").strip()

            siswa_row = None
            if id_terkait:
                s_res = supabase.table("siswa").select("*").eq("id", id_terkait).limit(1).execute()
                if s_res.data:
                    siswa_row = s_res.data[0]
            if not siswa_row and nama_ortu:
                s_res = supabase.table("siswa").select("*").ilike("nama_ortu", f"%{nama_ortu}%").limit(1).execute()
                if s_res.data:
                    siswa_row = s_res.data[0]

            if not siswa_row:
                return {"ok": False, "message": "Data ananda tidak ditemukan untuk akun orang tua ini."}

            q = (
                supabase.table("absensi")
                .select("*")
                .eq("tipe", "Siswa")
                .eq("id_target", str(siswa_row["id"]))
                .order("tanggal", desc=True)
            )
            if tgl_mulai:
                q = q.gte("tanggal", tgl_mulai)
            if tgl_selesai:
                q = q.lte("tanggal", tgl_selesai)
            logs = q.execute().data or []

            return {
                "ok": True,
                "nama_siswa": siswa_row.get("nama", "-"),
                "kelas": siswa_row.get("kelas", "-"),
                "data": logs,
            }

        elif action == "getRekapAbsensiKelas":
            tipe = str(payload.get("tipe") or "Siswa").strip()
            tgl_mulai = str(payload.get("tgl_mulai") or "").strip()
            tgl_selesai = str(payload.get("tgl_selesai") or "").strip()
            kelas = str(payload.get("kelas") or "").strip()

            q = supabase.table("absensi").select("*").eq("tipe", tipe).order("tanggal")
            if tgl_mulai:
                q = q.gte("tanggal", tgl_mulai)
            if tgl_selesai:
                q = q.lte("tanggal", tgl_selesai)
            if tipe == "Siswa" and kelas:
                q = q.eq("kelas", kelas)

            logs = q.execute().data or []
            if not logs:
                return {"ok": True, "data": []}

            tanggal_list = sorted({r["tanggal"] for r in logs if r.get("tanggal")})
            grouped: Dict[str, Dict[str, Any]] = {}
            for r in logs:
                key = str(r.get("id_target") or r.get("nama") or "")
                if key not in grouped:
                    grouped[key] = {
                        "ID": r.get("id_target", "-"),
                        "Nama": r.get("nama", "-"),
                        "Kelas": r.get("kelas", "-") if tipe == "Siswa" else "Guru",
                    }
                    for t in tanggal_list:
                        grouped[key][t] = "-"
                grouped[key][r["tanggal"]] = r.get("status", "H")

            return {"ok": True, "data": list(grouped.values())}

        # --------------------------------------------------
        # G. KALENDER AKADEMIK & KBM
        # --------------------------------------------------
        elif action == "getKalender":
            res = supabase.table("kalender").select("*").order("tanggal", desc=True).execute()
            return {"ok": True, "data": res.data or []}

        elif action == "simpanKalender":
            tgl = str(payload.get("tanggal") or "").strip()
            status = str(payload.get("status") or "Belajar").strip()
            ket = str(payload.get("keterangan") or "").strip()
            if status == "Belajar":
                supabase.table("kalender").delete().eq("tanggal", tgl).execute()
            else:
                supabase.table("kalender").upsert({"tanggal": tgl, "status": status, "keterangan": ket}).execute()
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
