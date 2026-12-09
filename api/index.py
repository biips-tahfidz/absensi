import os
from datetime import datetime, timezone, timedelta
from typing import Optional, List
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from supabase import create_client, Client

app = FastAPI(title="API Absensi Bina Ilmu Blora")

# Izinkan akses dari GitHub Pages & lokal
app.add_middleware(
    CORSMiddleware,
    allow_origins=["https://binailmublora.github.io", "*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

def get_supabase() -> Client:
    url = os.environ.get("SUPABASE_URL", "https://wnclszzwknhswmxgjqzr.supabase.co").strip()
    key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if not key:
        raise HTTPException(status_code=500, detail="SUPABASE_SERVICE_ROLE_KEY belum diisi di Vercel Environment Variables")
    return create_client(url, key)

WIB = timezone(timedelta(hours=7))


def now_wib():
    return datetime.now(WIB)


# --- MODELS ---
class LoginRequest(BaseModel):
    email: str
    pin: str


class FaceLoginRequest(BaseModel):
    email: str


class ScanRequest(BaseModel):
    barcode_id: str
    diinput_oleh: Optional[str] = "Portal Scan"


class ManualSiswaItem(BaseModel):
    id_siswa: str
    nama: str
    kelas: str
    status: str  # 'H', 'Masuk', 'S', 'I', 'Alpha'
    keterangan: Optional[str] = None


class ManualSiswaBatchRequest(BaseModel):
    tanggal: str  # Format 'YYYY-MM-DD'
    diinput_oleh: str
    items: List[ManualSiswaItem]


class ManualGuruRequest(BaseModel):
    tanggal: str  # Format 'YYYY-MM-DD'
    id_guru: str
    nama: str
    jabatan: str
    status: str  # 'Masuk', 'Izin', 'Sakit', 'Alpha'
    diinput_oleh: str
    keterangan: Optional[str] = None


class KalenderRequest(BaseModel):
    tanggal: str
    keterangan: str
    jenis: Optional[str] = "Libur"
    diubah_oleh: Optional[str] = "Admin"


# --- ENDPOINTS ---
@app.get("/")
def health_check():
    return {"status": "online", "sekolah": "Bina Ilmu Blora", "waktu_wib": now_wib().isoformat()}


# 1. AUTH (Login Email + PIN & Ambil Data FaceDescriptor)
@app.post("/api/login")
def login(payload: LoginRequest):
    res = (
        supabase.table("binailmu_users")
        .select("id, email, nama, role, id_terkait, foto")
        .ilike("email", payload.email.strip())
        .eq("pin", str(payload.pin).strip())
        .execute()
    )
    if not res.data:
        raise HTTPException(status_code=401, detail="Email atau PIN tidak sesuai")
    return {"status": "success", "users": res.data}


@app.get("/api/users/faces")
def get_face_descriptors():
    res = (
        supabase.table("binailmu_users")
        .select("id, email, nama, role, id_terkait, face_descriptor")
        .not_.is_("face_descriptor", "null")
        .execute()
    )
    return {"status": "success", "data": res.data}


# 2. SCAN BARCODE OTOMATIS (Deteksi Siswa SIS-... maupun Guru GRU-...)
@app.post("/api/scan")
def scan_barcode(payload: ScanRequest):
    kode = payload.barcode_id.strip()
    sekarang = now_wib()
    tgl_str = sekarang.strftime("%Y-%m-%d")
    jam_str = sekarang.strftime("%H:%M:%S")
    iso_now = sekarang.isoformat()

    # Cek apakah hari ini libur di kalender
    kal = supabase.table("binailmu_kalender").select("*").eq("tanggal", tgl_str).execute()
    if kal.data:
        return {
            "status": "warning",
            "message": f"Hari ini tercatat libur/kegiatan: {kal.data[0]['keterangan']}",
        }

    # A. Jika Barcode Siswa (awalan SIS-)
    if kode.upper().startswith("SIS-"):
        siswa_res = (
            supabase.table("binailmu_siswa")
            .select("*")
            .eq("barcode_id", kode)
            .eq("status_aktif", "Ya")
            .execute()
        )
        if not siswa_res.data:
            raise HTTPException(status_code=404, detail="Barcode siswa tidak ditemukan atau nonaktif")

        siswa = siswa_res.data[0]
        # Cek apakah sudah absen hari ini
        cek = (
            supabase.table("binailmu_absensi_siswa")
            .select("id, status, jam")
            .eq("id_siswa", siswa["id_siswa"])
            .gte("tanggal", f"{tgl_str}T00:00:00+07:00")
            .lte("tanggal", f"{tgl_str}T23:59:59+07:00")
            .execute()
        )
        if cek.data and cek.data[0]["status"] in ["Masuk", "H"]:
            return {
                "status": "warning",
                "tipe": "siswa",
                "message": f"{siswa['nama']} sudah tercatat masuk pukul {cek.data[0]['jam']}",
                "data": siswa,
            }

        record = {
            "tanggal": iso_now,
            "id_siswa": siswa["id_siswa"],
            "nama": siswa["nama"],
            "kelas": siswa["kelas"],
            "status": "Masuk",
            "jam": jam_str,
            "metode": "Otomatis",
            "diinput_oleh": payload.diinput_oleh,
        }
        if cek.data:
            supabase.table("binailmu_absensi_siswa").update(record).eq("id", cek.data[0]["id"]).execute()
        else:
            supabase.table("binailmu_absensi_siswa").insert(record).execute()

        return {
            "status": "success",
            "tipe": "siswa",
            "message": f"Absensi siswa berhasil: {siswa['nama']} ({siswa['kelas']})",
            "jam": jam_str,
            "data": siswa,
        }

    # B. Jika Barcode Guru (awalan GRU-)
    elif kode.upper().startswith("GRU-"):
        guru_res = (
            supabase.table("binailmu_guru")
            .select("*")
            .eq("barcode_id", kode)
            .eq("status_aktif", "Ya")
            .execute()
        )
        if not guru_res.data:
            raise HTTPException(status_code=404, detail="Barcode guru tidak ditemukan atau nonaktif")

        guru = guru_res.data[0]
        cek = (
            supabase.table("binailmu_absensi_guru")
            .select("id, status, jam")
            .eq("id_guru", guru["id_guru"])
            .gte("tanggal", f"{tgl_str}T00:00:00+07:00")
            .lte("tanggal", f"{tgl_str}T23:59:59+07:00")
            .execute()
        )
        if cek.data and cek.data[0]["status"] == "Masuk":
            return {
                "status": "warning",
                "tipe": "guru",
                "message": f"{guru['nama']} sudah tercatat masuk pukul {cek.data[0]['jam']}",
                "data": guru,
            }

        record = {
            "tanggal": iso_now,
            "id_guru": guru["id_guru"],
            "nama": guru["nama"],
            "jabatan": guru["jabatan"],
            "status": "Masuk",
            "jam": jam_str,
            "metode": "Otomatis",
            "diinput_oleh": payload.diinput_oleh,
        }
        if cek.data:
            supabase.table("binailmu_absensi_guru").update(record).eq("id", cek.data[0]["id"]).execute()
        else:
            supabase.table("binailmu_absensi_guru").insert(record).execute()

        return {
            "status": "success",
            "tipe": "guru",
            "message": f"Absensi guru berhasil: {guru['nama']}",
            "jam": jam_str,
            "data": guru,
        }

    else:
        raise HTTPException(status_code=400, detail="Format barcode tidak dikenali (harus SIS- atau GRU-)")


# 3. ABSENSI MANUAL SISWA (Batch per Kelas)
@app.post("/api/absensi/siswa/manual")
def absensi_siswa_manual(payload: ManualSiswaBatchRequest):
    jam_str = now_wib().strftime("%H:%M:%S")
    tgl_iso = f"{payload.tanggal}T{jam_str}+07:00"

    for item in payload.items:
        cek = (
            supabase.table("binailmu_absensi_siswa")
            .select("id")
            .eq("id_siswa", item.id_siswa)
            .gte("tanggal", f"{payload.tanggal}T00:00:00+07:00")
            .lte("tanggal", f"{payload.tanggal}T23:59:59+07:00")
            .execute()
        )
        record = {
            "tanggal": tgl_iso,
            "id_siswa": item.id_siswa,
            "nama": item.nama,
            "kelas": item.kelas,
            "status": item.status,
            "jam": jam_str if item.status in ["H", "Masuk"] else None,
            "metode": "Manual Halaman Guru",
            "diinput_oleh": payload.diinput_oleh,
            "keterangan": item.keterangan,
        }
        if cek.data:
            supabase.table("binailmu_absensi_siswa").update(record).eq("id", cek.data[0]["id"]).execute()
        else:
            supabase.table("binailmu_absensi_siswa").insert(record).execute()

    return {"status": "success", "message": f"{len(payload.items)} data absensi siswa disimpan"}


# 4. ABSENSI MANUAL GURU (Halaman Kepsek)
@app.post("/api/absensi/guru/manual")
def absensi_guru_manual(payload: ManualGuruRequest):
    jam_str = now_wib().strftime("%H:%M:%S")
    tgl_iso = f"{payload.tanggal}T{jam_str}+07:00"

    cek = (
        supabase.table("binailmu_absensi_guru")
        .select("id")
        .eq("id_guru", payload.id_guru)
        .gte("tanggal", f"{payload.tanggal}T00:00:00+07:00")
        .lte("tanggal", f"{payload.tanggal}T23:59:59+07:00")
        .execute()
    )
    record = {
        "tanggal": tgl_iso,
        "id_guru": payload.id_guru,
        "nama": payload.nama,
        "jabatan": payload.jabatan,
        "status": payload.status,
        "jam": jam_str if payload.status == "Masuk" else None,
        "metode": "Manual Halaman Kepsek",
        "diinput_oleh": payload.diinput_oleh,
        "keterangan": payload.keterangan,
    }
    if cek.data:
        supabase.table("binailmu_absensi_guru").update(record).eq("id", cek.data[0]["id"]).execute()
    else:
        supabase.table("binailmu_absensi_guru").insert(record).execute()

    return {"status": "success", "message": f"Absensi {payload.nama} berhasil disimpan"}


# 5. DATA MASTER & REKAP
@app.get("/api/master")
def get_master_data():
    siswa = supabase.table("binailmu_siswa").select("*").eq("status_aktif", "Ya").order("kelas").order("nama").execute().data
    guru = supabase.table("binailmu_guru").select("*").eq("status_aktif", "Ya").order("nama").execute().data
    config = supabase.table("binailmu_config").select("*").execute().data
    return {"status": "success", "siswa": siswa, "guru": guru, "config": config}


@app.get("/api/rekap/siswa")
def rekap_siswa(
    tanggal_mulai: str = Query(...),
    tanggal_akhir: str = Query(...),
    kelas: Optional[str] = None,
    id_siswa: Optional[str] = None,
):
    query = (
        supabase.table("binailmu_absensi_siswa")
        .select("*")
        .gte("tanggal", f"{tanggal_mulai}T00:00:00+07:00")
        .lte("tanggal", f"{tanggal_akhir}T23:59:59+07:00")
        .order("tanggal", desc=True)
    )
    if kelas:
        query = query.ilike("kelas", kelas.strip())
    if id_siswa:
        query = query.eq("id_siswa", id_siswa.strip())
    return {"status": "success", "data": query.execute().data}


@app.get("/api/rekap/guru")
def rekap_guru(tanggal_mulai: str = Query(...), tanggal_akhir: str = Query(...)):
    res = (
        supabase.table("binailmu_absensi_guru")
        .select("*")
        .gte("tanggal", f"{tanggal_mulai}T00:00:00+07:00")
        .lte("tanggal", f"{tanggal_akhir}T23:59:59+07:00")
        .order("tanggal", desc=True)
        .execute()
    )
    return {"status": "success", "data": res.data}


# 6. KALENDER
@app.get("/api/kalender")
def get_kalender():
    res = supabase.table("binailmu_kalender").select("*").order("tanggal").execute()
    return {"status": "success", "data": res.data}


@app.post("/api/kalender")
def save_kalender(payload: KalenderRequest):
    res = supabase.table("binailmu_kalender").upsert(
        {
            "tanggal": payload.tanggal,
            "keterangan": payload.keterangan,
            "jenis": payload.jenis,
            "diubah_oleh": payload.diubah_oleh,
            "tanggal_perubahan": now_wib().isoformat(),
        },
        on_conflict="tanggal",
    ).execute()
    return {"status": "success", "data": res.data}
