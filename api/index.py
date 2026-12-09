import os
import json
import random
from datetime import datetime, timezone, timedelta
from typing import Optional, List, Any, Dict
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from supabase import create_client, Client

app = FastAPI(title="API Absensi Bina Ilmu Blora - Full Unified")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

WIB = timezone(timedelta(hours=7))

def get_wib_now():
    return datetime.now(WIB)

def get_supabase() -> Client:
    url = os.environ.get("SUPABASE_URL", "").strip()
    key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if not url or not key:
        raise HTTPException(status_code=500, detail="Konfigurasi SUPABASE_URL atau SUPABASE_SERVICE_ROLE_KEY belum diatur di Vercel.")
    return create_client(url, key)

def norm_tgl(val: Any) -> str:
    if not val:
        return ""
    s = str(val).strip()
    if "T" in s:
        s = s.split("T")[0]
    if "/" in s:
        p = s.split("/")
        if len(p) == 3:
            if len(p[0]) == 4:
                return f"{p[0]}-{p[1].zfill(2)}-{p[2].zfill(2)}"
            return f"{p[2]}-{p[0].zfill(2)}-{p[1].zfill(2)}"
    return s

# =========================================================================
# MODEL PAYLOAD REST API
# =========================================================================
class LoginRequest(BaseModel):
    email: str
    pin: str

class ScanRequest(BaseModel):
    barcode_id: str
    diinput_oleh: Optional[str] = "Scanner QR"
    tipe_absen: Optional[str] = "Kedatangan"

class SiswaAbsenItem(BaseModel):
    id_siswa: str
    nama: str
    kelas: str
    status: str
    keterangan: Optional[str] = ""

class ManualSiswaRequest(BaseModel):
    tanggal: str
    diinput_oleh: str
    items: List[SiswaAbsenItem]

class ManualGuruRequest(BaseModel):
    tanggal: str
    id_guru: str
    nama: str
    jabatan: str
    status: str
    diinput_oleh: str
    keterangan: Optional[str] = ""

# =========================================================================
# FUNGSI INTI (SETARA CODE.GS)
# =========================================================================

def fn_get_kalender(sb: Client):
    try:
        res = sb.table("binailmu_kalender").select("*").order("tanggal").execute()
        return {"ok": True, "status": "success", "data": res.data or []}
    except Exception:
        return {"ok": True, "status": "success", "data": []}

def fn_simpan_kalender(sb: Client, payload: dict):
    tgl = norm_tgl(payload.get("tanggal"))
    status = str(payload.get("status") or "Belajar").strip()
    ket = str(payload.get("keterangan") or "").strip()
    if not tgl:
        return {"ok": False, "message": "Tanggal tidak valid!"}
    if status in ["Belajar", ""]:
        sb.table("binailmu_kalender").delete().eq("tanggal", tgl).execute()
    else:
        sb.table("binailmu_kalender").upsert({
            "tanggal": tgl,
            "status": status,
            "keterangan": ket
        }).execute()
    return {"ok": True, "status": "success", "message": "Kalender akademik berhasil disimpan!"}

def fn_get_kbm_map(sb: Client) -> Dict[str, dict]:
    kbm_map = {}
    try:
        res = sb.table("binailmu_kalender").select("*").execute()
        for r in (res.data or []):
            if r.get("status") and r.get("status") != "Belajar":
                kbm_map[r["tanggal"]] = {
                    "status": r["status"],
                    "keterangan": r.get("keterangan", "")
                }
    except Exception:
        pass
    return kbm_map

def fn_get_pengaturan(sb: Client):
    settings = {
        "nama_sekolah": "Bina Ilmu Blora - E-Absensi",
        "logo_sekolah": "binailmu.png",
        "jam_masuk": "07:00",
        "jam_pulang": "14:00"
    }
    try:
        res = sb.table("binailmu_pengaturan").select("*").execute()
        for r in (res.data or []):
            k = str(r.get("kunci", "")).strip().lower()
            if k:
                settings[k] = str(r.get("nilai", ""))
    except Exception:
        pass
    return {"ok": True, "status": "success", "data": settings, "settings": settings}

def fn_simpan_pengaturan(sb: Client, payload: dict):
    keys = ["nama_sekolah", "logo_sekolah", "jam_masuk", "jam_pulang"]
    for k in keys:
        if k in payload and payload[k] is not None:
            sb.table("binailmu_pengaturan").upsert({
                "kunci": k,
                "nilai": str(payload[k]).strip()
            }).execute()
    return {"ok": True, "status": "success", "message": "Pengaturan sekolah berhasil disimpan!"}

def fn_get_daftar_kelas(sb: Client):
    res = sb.table("binailmu_siswa").select("kelas").execute()
    kelas_set = sorted(list({r["kelas"].strip() for r in (res.data or []) if r.get("kelas")}))
    return {"ok": True, "status": "success", "kelas": kelas_set, "data": kelas_set}

def fn_get_siswa_by_kelas(sb: Client, kelas_input: str = "", tanggal_input: str = ""):
    kelas_target = (kelas_input or "").strip().lower().replace(" ", "")
    res_s = sb.table("binailmu_siswa").select("*").order("nama").execute()
    siswa_all = res_s.data or []

    absen_map = {}
    tgl_clean = norm_tgl(tanggal_input)
    if tgl_clean:
        res_a = sb.table("binailmu_absensi_siswa").select("*").eq("tanggal", tgl_clean).execute()
        for a in (res_a.data or []):
            absen_map[a["id_siswa"]] = a.get("status", "H")

    list_siswa = []
    for s in siswa_all:
        k_val = (s.get("kelas") or "").strip()
        k_clean = k_val.lower().replace(" ", "")
        if kelas_target in ["", "semua"] or k_clean == kelas_target or kelas_target in k_clean:
            st = absen_map.get(s["id_siswa"], "H")
            st_short = st.upper()[:1] if st else "H"
            list_siswa.append({
                "ID_Siswa": s["id_siswa"],
                "id_siswa": s["id_siswa"],
                "id": s["id_siswa"],
                "Nama": s["nama"],
                "nama": s["nama"],
                "nama_lengkap": s["nama"],
                "Kelas": k_val,
                "kelas": k_val,
                "barcode_id": s.get("barcode_id", ""),
                "Status": st_short,
                "status": st_short
            })

    kbm_map = fn_get_kbm_map(sb)
    kbm_info = kbm_map.get(tgl_clean, {"status": "Belajar", "keterangan": ""})
    return {
        "ok": True,
        "status": "success",
        "data": list_siswa,
        "siswa": list_siswa,
        "result": list_siswa,
        "kbm_info": kbm_info
    }

def fn_simpan_absensi_siswa(sb: Client, payload: dict):
    tgl_target = norm_tgl(payload.get("tanggal") or payload.get("tgl") or get_wib_now().strftime("%Y-%m-%d"))
    kelas_input = payload.get("kelas", "")
    items = payload.get("data") or payload.get("siswa") or payload.get("items") or []
    nama_user = payload.get("nama_user") or payload.get("diinput_oleh") or "Guru"
    jam_now = get_wib_now().strftime("%H:%M:%S")

    for item in items:
        id_siswa = str(item.get("id_siswa") or item.get("id") or "").strip()
        if not id_siswa:
            continue
        status_raw = str(item.get("status") or "H").strip().upper()
        status_code = status_raw[:1] if status_raw else "H"
        nama_siswa = item.get("nama") or item.get("nama_lengkap") or item.get("Nama") or "-"
        kls = item.get("kelas") or item.get("Kelas") or kelas_input
        ket = item.get("keterangan") or ""

        existing = sb.table("binailmu_absensi_siswa").select("id").eq("tanggal", tgl_target).eq("id_siswa", id_siswa).execute()
        row_data = {
            "tanggal": tgl_target,
            "id_siswa": id_siswa,
            "nama": nama_siswa,
            "kelas": kls,
            "status": status_code,
            "jam": jam_now,
            "metode": "Manual Halaman Guru",
            "diinput_oleh": nama_user,
            "keterangan": ket
        }
        if existing.data:
            sb.table("binailmu_absensi_siswa").update(row_data).eq("id", existing.data[0]["id"]).execute()
        else:
            sb.table("binailmu_absensi_siswa").insert(row_data).execute()

    return {"ok": True, "status": "success", "message": "Absensi berhasil disimpan!"}

def fn_get_guru_list(sb: Client, tanggal_input: str = ""):
    res_g = sb.table("binailmu_guru").select("*").order("nama").execute()
    guru_all = res_g.data or []

    absen_map = {}
    tgl_clean = norm_tgl(tanggal_input)
    if tgl_clean:
        res_a = sb.table("binailmu_absensi_guru").select("*").eq("tanggal", tgl_clean).execute()
        for a in (res_a.data or []):
            absen_map[a["id_guru"]] = a.get("status", "Masuk")

    list_guru = []
    for g in guru_all:
        st = absen_map.get(g["id_guru"], "Masuk")
        list_guru.append({
            "id_guru": g["id_guru"],
            "nama": g["nama"],
            "jabatan": g.get("jabatan", "Guru"),
            "barcode_id": g.get("barcode_id", ""),
            "status": st,
            "status_code": st.upper()[:1] if st else "M"
        })

    kbm_map = fn_get_kbm_map(sb)
    kbm_info = kbm_map.get(tgl_clean, {"status": "Belajar", "keterangan": ""})
    return {
        "ok": True,
        "status": "success",
        "guru": list_guru,
        "data": list_guru,
        "kbm_info": kbm_info
    }

def fn_simpan_absensi_guru(sb: Client, payload: dict):
    tgl_target = norm_tgl(payload.get("tanggal") or payload.get("tgl") or get_wib_now().strftime("%Y-%m-%d"))
    items = payload.get("data") or payload.get("guru") or []
    nama_user = payload.get("nama_user") or payload.get("diinput_oleh") or "Kepala Sekolah"
    jam_now = get_wib_now().strftime("%H:%M:%S")

    for item in items:
        id_guru = str(item.get("id_guru") or item.get("id") or "").strip()
        if not id_guru:
            continue
        status_guru = str(item.get("status") or "Masuk").strip()
        nama_guru = item.get("nama") or "-"
        jabatan = item.get("jabatan") or "Guru"
        ket = item.get("keterangan") or ""

        existing = sb.table("binailmu_absensi_guru").select("id").eq("tanggal", tgl_target).eq("id_guru", id_guru).execute()
        row_data = {
            "tanggal": tgl_target,
            "id_guru": id_guru,
            "nama": nama_guru,
            "jabatan": jabatan,
            "status": status_guru,
            "jam": jam_now,
            "metode": "Manual Halaman Kepsek",
            "diinput_oleh": nama_user,
            "keterangan": ket
        }
        if existing.data:
            sb.table("binailmu_absensi_guru").update(row_data).eq("id", existing.data[0]["id"]).execute()
        else:
            sb.table("binailmu_absensi_guru").insert(row_data).execute()

    return {"ok": True, "status": "success", "message": "Absensi guru berhasil disimpan!"}

def fn_get_rekap(sb: Client, payload: dict):
    tipe = str(payload.get("tipe") or "Siswa").strip()
    kelas_input = str(payload.get("kelas") or "").strip().lower().replace(" ", "")
    id_siswa_input = str(payload.get("id_siswa") or "").strip()
    tgl_mulai = norm_tgl(payload.get("tgl_mulai") or payload.get("dari_tanggal") or payload.get("tanggal_mulai") or payload.get("bulanMulai"))
    tgl_selesai = norm_tgl(payload.get("tgl_selesai") or payload.get("sampai_tanggal") or payload.get("tanggal_selesai") or payload.get("bulanSelesai"))

    kbm_map = fn_get_kbm_map(sb)
    rekap_filtered = []

    if tipe == "Guru":
        query = sb.table("binailmu_absensi_guru").select("*")
        if tgl_mulai:
            query = query.gte("tanggal", tgl_mulai)
        if tgl_selesai:
            query = query.lte("tanggal", tgl_selesai)
        rows = query.order("tanggal", desc=True).execute().data or []

        for r in rows:
            u_tgl = norm_tgl(r.get("tanggal"))
            final_status = r.get("status") or "Masuk"
            final_ket = r.get("keterangan") or "-"
            if u_tgl in kbm_map:
                if kbm_map[u_tgl]["status"] == "Libur":
                    final_status = "Libur"
                    final_ket = kbm_map[u_tgl]["keterangan"] or "Libur Akademik"
                elif kbm_map[u_tgl]["status"] == "Kegiatan":
                    final_status = "Kegiatan"
                    final_ket = kbm_map[u_tgl]["keterangan"] or "Kegiatan Sekolah"

            rekap_filtered.append({
                "Tanggal": u_tgl,
                "ID_Guru": r.get("id_guru", ""),
                "Nama": r.get("nama", ""),
                "Jabatan": r.get("jabatan", ""),
                "Status": final_status,
                "Jam": r.get("jam") or "-",
                "Metode": r.get("metode") or "-",
                "Diinput_Oleh": r.get("diinput_oleh") or "-",
                "Keterangan": final_ket
            })
    else:
        query = sb.table("binailmu_absensi_siswa").select("*")
        if tgl_mulai:
            query = query.gte("tanggal", tgl_mulai)
        if tgl_selesai:
            query = query.lte("tanggal", tgl_selesai)
        if id_siswa_input:
            query = query.eq("id_siswa", id_siswa_input)
        rows = query.order("tanggal", desc=True).execute().data or []

        for r in rows:
            k_val = str(r.get("kelas") or "").strip()
            k_clean = k_val.lower().replace(" ", "")
            if kelas_input not in ["", "semua"] and k_clean != kelas_input and kelas_input not in k_clean:
                continue

            u_tgl = norm_tgl(r.get("tanggal"))
            final_status = str(r.get("status") or "H").strip()
            if u_tgl in kbm_map:
                if kbm_map[u_tgl]["status"] == "Libur":
                    final_status = "L"
                elif kbm_map[u_tgl]["status"] == "Kegiatan":
                    final_status = "K"
            elif final_status not in ["L", "K"]:
                final_status = final_status.upper()[:1] or "H"

            rekap_filtered.append({
                "Tanggal": u_tgl,
                "ID_Siswa": r.get("id_siswa", ""),
                "Nama": r.get("nama", ""),
                "Kelas": k_val,
                "Status": final_status,
                "Jam": r.get("jam") or "-",
                "Metode": r.get("metode") or "-",
                "Diinput_Oleh": r.get("diinput_oleh") or "-"
            })

    return {
        "ok": True,
        "status": "success",
        "data": rekap_filtered,
        "result": rekap_filtered,
        "total_data": len(rekap_filtered)
    }

def fn_get_absensi_ortu(sb: Client, payload: dict):
    nama_ortu = str(payload.get("nama_ortu") or "").strip().lower()
    id_terkait = str(payload.get("id_terkait") or "").strip()

    if not id_terkait and nama_ortu:
        u_res = sb.table("binailmu_users").select("*").execute().data or []
        for u in u_res:
            if nama_ortu in str(u.get("nama", "")).lower() or nama_ortu == str(u.get("email", "")).lower():
                if u.get("id_terkait"):
                    id_terkait = str(u["id_terkait"]).replace("SIS-", "").split("-")[0].strip()
                    break

    if not id_terkait:
        return {"ok": False, "message": "Data ananda untuk akun wali murid ini belum terhubung."}

    s_res = sb.table("binailmu_siswa").select("*").eq("id_siswa", id_terkait).execute().data or []
    nama_siswa = s_res[0]["nama"] if s_res else id_terkait
    kelas_siswa = s_res[0]["kelas"] if s_res else ""

    rekap = fn_get_rekap(sb, {
        "id_siswa": id_terkait,
        "kelas": kelas_siswa,
        "tgl_mulai": payload.get("tgl_mulai"),
        "tgl_selesai": payload.get("tgl_selesai")
    })
    return {
        "ok": True,
        "status": "success",
        "nama_siswa": nama_siswa,
        "kelas": kelas_siswa,
        "data": rekap.get("data", [])
    }

def fn_get_data_kepsek(sb: Client):
    tgl_target = get_wib_now().strftime("%Y-%m-%d")
    s_rows = sb.table("binailmu_absensi_siswa").select("status").eq("tanggal", tgl_target).execute().data or []
    g_rows = sb.table("binailmu_absensi_guru").select("status").eq("tanggal", tgl_target).execute().data or []

    s_stat = {"hadir": 0, "sakit": 0, "izin": 0, "alpha": 0}
    for r in s_rows:
        st = str(r.get("status") or "").upper()[:1]
        if st in ["H", "M"]: s_stat["hadir"] += 1
        elif st == "S": s_stat["sakit"] += 1
        elif st == "I": s_stat["izin"] += 1
        elif st == "A": s_stat["alpha"] += 1

    g_stat = {"hadir": 0, "sakit": 0, "izin": 0, "alpha": 0}
    for r in g_rows:
        st = str(r.get("status") or "").upper()[:1]
        if st in ["H", "M"]: g_stat["hadir"] += 1
        elif st == "S": g_stat["sakit"] += 1
        elif st == "I": g_stat["izin"] += 1
        elif st == "A": g_stat["alpha"] += 1

    stats = {
        "guruHadir": g_stat["hadir"],
        "guruSakit": g_stat["sakit"],
        "guruIzin": g_stat["izin"],
        "guruAlpha": g_stat["alpha"],
        "siswaHadir": s_stat["hadir"],
        "siswaSakit": s_stat["sakit"],
        "siswaIzin": s_stat["izin"],
        "siswaAlpha": s_stat["alpha"]
    }
    details = {
        "guruKeterangan": f"Hadir: {stats['guruHadir']}, Sakit: {stats['guruSakit']}, Izin: {stats['guruIzin']}, Alpha: {stats['guruAlpha']}",
        "siswaKeterangan": f"Hadir: {stats['siswaHadir']}, Sakit: {stats['siswaSakit']}, Izin: {stats['siswaIzin']}, Alpha: {stats['siswaAlpha']}"
    }
    kbm_map = fn_get_kbm_map(sb)
    return {
        "ok": True,
        "status": "success",
        "stats": stats,
        "details": details,
        "kbm_info": kbm_map.get(tgl_target, {"status": "Belajar", "keterangan": ""})
    }

def fn_get_users(sb: Client):
    rows = sb.table("binailmu_users").select("*").order("nama").execute().data or []
    list_user = []
    for u in rows:
        desc = u.get("face_descriptor")
        desc_str = json.dumps(desc) if isinstance(desc, (list, dict)) else str(desc or "")
        list_user.append({
            "db_id": u.get("id"),
            "id": u.get("id_terkait") or str(u.get("id", "")),
            "id_terkait": u.get("id_terkait") or "",
            "nama": u.get("nama") or "-",
            "email": u.get("email") or "",
            "pin": u.get("pin") or "",
            "role": u.get("role") or "Guru",
            "foto": u.get("foto") or "",
            "hasFaceDescriptor": len(desc_str) > 10
        })
    return {"ok": True, "status": "success", "data": list_user}

def fn_simpan_user(sb: Client, payload: dict):
    nama = str(payload.get("nama") or "").strip()
    email = str(payload.get("email") or "").strip().lower()
    pin = str(payload.get("pin") or "").strip()
    role = str(payload.get("role") or "Guru").strip()
    id_terkait = str(payload.get("id_terkait") or payload.get("id") or "").strip()
    foto = str(payload.get("foto") or "").strip()
    desc = payload.get("faceDescriptor") or payload.get("face_descriptor")

    if not nama or not email:
        return {"ok": False, "message": "Nama dan Email pengguna wajib diisi!"}

    if not id_terkait:
        prefix = "USR"
        if "kepala" in role.lower(): prefix = "KPS"
        elif "guru" in role.lower(): prefix = "GRU"
        elif "orang" in role.lower(): prefix = "ORT"
        id_terkait = f"{prefix}{random.randint(1000, 9999)}"

    if isinstance(desc, str) and desc.strip():
        try:
            desc = json.loads(desc)
        except Exception:
            pass

    existing = sb.table("binailmu_users").select("*").eq("email", email).eq("role", role).execute().data
    if not existing and id_terkait:
        existing = sb.table("binailmu_users").select("*").eq("id_terkait", id_terkait).execute().data

    data_save = {
        "email": email,
        "nama": nama,
        "role": role,
        "id_terkait": id_terkait
    }
    if pin:
        data_save["pin"] = pin
    if foto:
        data_save["foto"] = foto
    if desc:
        data_save["face_descriptor"] = desc

    if existing:
        sb.table("binailmu_users").update(data_save).eq("id", existing[0]["id"]).execute()
        return {"ok": True, "status": "success", "message": f"Data pengguna '{nama}' berhasil dikoreksi!"}
    else:
        if "pin" not in data_save:
            data_save["pin"] = "1234"
        sb.table("binailmu_users").insert(data_save).execute()
        return {"ok": True, "status": "success", "message": f"Pengguna baru '{nama}' berhasil ditambahkan!"}

def fn_hapus_user(sb: Client, payload: dict):
    db_id = payload.get("db_id")
    id_terkait = str(payload.get("id") or payload.get("id_terkait") or "").strip()
    email = str(payload.get("email") or "").strip().lower()

    if db_id:
        sb.table("binailmu_users").delete().eq("id", db_id).execute()
        return {"ok": True, "status": "success", "message": "Pengguna berhasil dihapus!"}
    if id_terkait:
        sb.table("binailmu_users").delete().eq("id_terkait", id_terkait).execute()
        return {"ok": True, "status": "success", "message": "Pengguna berhasil dihapus!"}
    if email:
        sb.table("binailmu_users").delete().eq("email", email).execute()
        return {"ok": True, "status": "success", "message": "Pengguna berhasil dihapus!"}
    return {"ok": False, "message": "ID atau Email pengguna tidak ditemukan."}

def fn_scan_barcode(sb: Client, barcode_raw: str, diinput_oleh: str = "Scanner QR", tipe_absen: str = "Kedatangan"):
    barcode = (barcode_raw or "").strip()
    if not barcode:
        return {"ok": False, "status": "error", "msg": "Data ID atau QR Code kosong!", "message": "Data ID atau QR Code kosong!"}

    tgl_hari_ini = get_wib_now().strftime("%Y-%m-%d")
    jam_sekarang = get_wib_now().strftime("%H:%M:%S")

    # 1. Cek Master Siswa (by barcode_id atau id_siswa)
    s_res = sb.table("binailmu_siswa").select("*").eq("barcode_id", barcode).execute().data
    if not s_res:
        clean_id = barcode.replace("SIS-", "").split("-")[0].strip()
        s_res = sb.table("binailmu_siswa").select("*").eq("id_siswa", clean_id).execute().data

    if s_res:
        siswa = s_res[0]
        cek = sb.table("binailmu_absensi_siswa").select("*").eq("tanggal", tgl_hari_ini).eq("id_siswa", siswa["id_siswa"]).execute().data
        if cek and tipe_absen == "Kedatangan":
            msg = f"{siswa['nama']} sudah melakukan absensi hari ini pada pukul {cek[0]['jam']}."
            return {"ok": False, "status": "warning", "sudah_absen": True, "msg": msg, "message": msg, "data": siswa}

        if cek and tipe_absen == "Kepulangan":
            ket_lama = cek[0].get("keterangan") or ""
            ket_baru = f"{ket_lama} | Pulang: {jam_sekarang}".strip(" |")
            sb.table("binailmu_absensi_siswa").update({"keterangan": ket_baru}).eq("id", cek[0]["id"]).execute()
        else:
            sb.table("binailmu_absensi_siswa").insert({
                "tanggal": tgl_hari_ini,
                "id_siswa": siswa["id_siswa"],
                "nama": siswa["nama"],
                "kelas": siswa["kelas"],
                "status": "H",
                "jam": jam_sekarang,
                "metode": "QR Scan",
                "diinput_oleh": diinput_oleh,
                "keterangan": f"{tipe_absen} ({jam_sekarang})"
            }).execute()

        msg = f"Ahlan wa sahlan {siswa['nama']}! Absensi {tipe_absen} ({siswa['kelas']}) berhasil dicatat pukul {jam_sekarang}"
        return {
            "ok": True,
            "status": "success",
            "tipe": "Siswa",
            "entity": "Siswa",
            "id": siswa["id_siswa"],
            "nama": siswa["nama"],
            "detail": siswa["kelas"],
            "kelas": siswa["kelas"],
            "jam": jam_sekarang,
            "msg": msg,
            "message": msg,
            "sambutan": f"Ahlan wa sahlan {siswa['nama']}",
            "data": siswa
        }

    # 2. Cek Master Guru (by barcode_id atau id_guru)
    g_res = sb.table("binailmu_guru").select("*").eq("barcode_id", barcode).execute().data
    if not g_res:
        clean_id = barcode.replace("GRU-", "").split("-")[0].strip()
        g_res = sb.table("binailmu_guru").select("*").eq("id_guru", clean_id).execute().data

    if g_res:
        guru = g_res[0]
        cek = sb.table("binailmu_absensi_guru").select("*").eq("tanggal", tgl_hari_ini).eq("id_guru", guru["id_guru"]).execute().data
        if cek and tipe_absen == "Kedatangan":
            msg = f"{guru['nama']} sudah melakukan absensi hari ini pada pukul {cek[0]['jam']}."
            return {"ok": False, "status": "warning", "sudah_absen": True, "msg": msg, "message": msg, "data": guru}

        if cek and tipe_absen == "Kepulangan":
            ket_lama = cek[0].get("keterangan") or ""
            ket_baru = f"{ket_lama} | Pulang: {jam_sekarang}".strip(" |")
            sb.table("binailmu_absensi_guru").update({"keterangan": ket_baru}).eq("id", cek[0]["id"]).execute()
        else:
            sb.table("binailmu_absensi_guru").insert({
                "tanggal": tgl_hari_ini,
                "id_guru": guru["id_guru"],
                "nama": guru["nama"],
                "jabatan": guru["jabatan"],
                "status": "Masuk",
                "jam": jam_sekarang,
                "metode": "QR Scan",
                "diinput_oleh": diinput_oleh,
                "keterangan": f"{tipe_absen} ({jam_sekarang})"
            }).execute()

        msg = f"Ahlan wa sahlan {guru['nama']}! Absensi {tipe_absen} Guru berhasil dicatat pukul {jam_sekarang}"
        return {
            "ok": True,
            "status": "success",
            "tipe": "Guru",
            "entity": "Guru",
            "id": guru["id_guru"],
            "nama": guru["nama"],
            "detail": guru["jabatan"],
            "jam": jam_sekarang,
            "msg": msg,
            "message": msg,
            "sambutan": f"Ahlan wa sahlan {guru['nama']}",
            "data": guru
        }

    return {"ok": False, "status": "error", "msg": f"Barcode '{barcode}' tidak terdaftar di database.", "message": f"Barcode '{barcode}' tidak terdaftar di database."}

# =========================================================================
# ENDPOINT REST API MODERN & UNIFIED ACTION ROUTER (KOMPATIBEL CODE.GS)
# =========================================================================

@app.get("/")
@app.get("/api")
def health_check():
    return {
        "status": "online",
        "service": "API Absensi Sekolah Bina Ilmu Blora (Unified)",
        "supabase_url_terdeteksi": bool(os.environ.get("SUPABASE_URL")),
        "supabase_key_terdeteksi": bool(os.environ.get("SUPABASE_SERVICE_ROLE_KEY")),
        "waktu_wib": get_wib_now().strftime("%Y-%m-%d %H:%M:%S")
    }

@app.post("/api")
@app.post("/api/action")
async def unified_action_router(request: Request):
    """Router kompatibel 100% dengan format request Code.gs (action: ...)"""
    try:
        body = await request.json()
    except Exception:
        body = dict(request.query_params)

    action = str(body.get("action") or "").strip()
    sb = get_supabase()

    if action in ["getDaftarKelas", "getKelas"]:
        return fn_get_daftar_kelas(sb)
    elif action in ["getSiswaByKelas", "getSiswaKelas", "getSiswa", "getAbsensiSiswaPerHari"]:
        return fn_get_siswa_by_kelas(sb, body.get("kelas", ""), body.get("tanggal", ""))
    elif action in ["simpanAbsensiSiswa", "simpanAbsensi"]:
        return fn_simpan_absensi_siswa(sb, body)
    elif action in ["getRekapAbsensiKelas", "getRekapKelas", "getRekapanByKelas", "getRekapAnanda", "getRekapanBulanan"]:
        return fn_get_rekap(sb, body)
    elif action == "getAbsensiOrtu":
        return fn_get_absensi_ortu(sb, body)
    elif action == "loginPortal":
        email = str(body.get("username") or body.get("email") or "").strip().lower()
        pin = str(body.get("password") or body.get("pin") or "").strip()
        role_req = str(body.get("role") or "").strip().lower().replace(" ", "")
        res = sb.table("binailmu_users").select("id, email, nama, role, id_terkait, foto").eq("email", email).eq("pin", pin).execute()
        if not res.data:
            return {"ok": False, "msg": "Kombinasi Email dan PIN sandi tidak valid."}
        matched = res.data[0]
        for u in res.data:
            if u.get("role", "").lower().replace(" ", "") == role_req:
                matched = u
                break
        return {
            "ok": True,
            "auth_token": f"TKN_{matched['id']}_{int(get_wib_now().timestamp())}",
            "nama": matched["nama"],
            "role": matched["role"].replace(" ", ""),
            "idTerkait": matched.get("id_terkait") or "",
            "msg": "Autentikasi Berhasil"
        }
    elif action == "scanAbsen":
        raw_bc = body.get("barcodeId") or body.get("id") or body.get("id_user") or ""
        metode = body.get("metode") or "Scanner QR Code"
        tipe_absen = body.get("tipe_absen") or body.get("jenis") or "Kedatangan"
        return fn_scan_barcode(sb, raw_bc, metode, tipe_absen)
    elif action == "getDataKepsek":
        return fn_get_data_kepsek(sb)
    elif action in ["getAbsensiGuruPerHari", "getGuruPerHari", "getDaftarGuru"]:
        return fn_get_guru_list(sb, body.get("tanggal", ""))
    elif action == "simpanAbsensiGuru":
        return fn_simpan_absensi_guru(sb, body)
    elif action == "getKalender":
        return fn_get_kalender(sb)
    elif action == "simpanKalender":
        return fn_simpan_kalender(sb, body)
    elif action in ["getUsers", "getDataUser"]:
        return fn_get_users(sb)
    elif action in ["simpanUser", "saveUser"]:
        return fn_simpan_user(sb, body)
    elif action in ["hapusUser", "deleteUser"]:
        return fn_hapus_user(sb, body)
    elif action in ["getFaceProfiles", "getFaces"]:
        res = sb.table("binailmu_users").select("id, email, nama, role, id_terkait, foto, face_descriptor").not_.is_("face_descriptor", "null").execute()
        profiles = []
        for u in (res.data or []):
            r_clean = u.get("role", "").replace(" ", "")
            profiles.append({
                "id": u.get("id_terkait") or str(u["id"]),
                "email": u.get("email"),
                "nama": u.get("nama"),
                "role": r_clean,
                "id_terkait": u.get("id_terkait"),
                "foto": u.get("foto"),
                "faceDescriptor": u.get("face_descriptor")
            })
        return {"ok": True, "status": "success", "data": profiles}
    elif action in ["getPengaturan", "getSetting"]:
        return fn_get_pengaturan(sb)
    elif action in ["simpanPengaturan", "saveSetting"]:
        return fn_simpan_pengaturan(sb, body)

    return {"ok": False, "message": f"Aksi tidak dikenal: {action}"}

@app.post("/api/login")
def login(payload: LoginRequest):
    sb = get_supabase()
    res = sb.table("binailmu_users").select("id, email, nama, role, id_terkait, foto").eq("email", payload.email.strip().lower()).eq("pin", payload.pin.strip()).execute()
    if not res.data:
        raise HTTPException(status_code=401, detail="Email atau PIN tidak sesuai.")
    return {"status": "success", "users": res.data}

@app.get("/api/users/faces")
def get_face_users():
    sb = get_supabase()
    res = sb.table("binailmu_users").select("id, email, nama, role, id_terkait, face_descriptor").not_.is_("face_descriptor", "null").execute()
    return {"status": "success", "data": res.data}

@app.get("/api/master")
def get_master_data():
    sb = get_supabase()
    siswa = sb.table("binailmu_siswa").select("*").order("kelas").order("nama").execute()
    guru = sb.table("binailmu_guru").select("*").order("nama").execute()
    return {"status": "success", "siswa": siswa.data, "guru": guru.data}

@app.post("/api/scan")
def scan_barcode(payload: ScanRequest):
    sb = get_supabase()
    res = fn_scan_barcode(sb, payload.barcode_id, payload.diinput_oleh or "Scanner QR", payload.tipe_absen or "Kedatangan")
    if not res.get("ok") and not res.get("sudah_absen"):
        raise HTTPException(status_code=404, detail=res.get("message"))
    return res

@app.post("/api/absensi/siswa/manual")
def simpan_absensi_siswa_manual(payload: ManualSiswaRequest):
    sb = get_supabase()
    return fn_simpan_absensi_siswa(sb, {
        "tanggal": payload.tanggal,
        "diinput_oleh": payload.diinput_oleh,
        "items": [i.dict() for i in payload.items]
    })

@app.post("/api/absensi/guru/manual")
def simpan_absensi_guru_manual(payload: ManualGuruRequest):
    sb = get_supabase()
    return fn_simpan_absensi_guru(sb, {
        "tanggal": payload.tanggal,
        "diinput_oleh": payload.diinput_oleh,
        "guru": [{
            "id_guru": payload.id_guru,
            "nama": payload.nama,
            "jabatan": payload.jabatan,
            "status": payload.status,
            "keterangan": payload.keterangan
        }]
    })

@app.get("/api/rekap/hari-ini")
def rekap_hari_ini(tanggal: Optional[str] = None):
    sb = get_supabase()
    tgl = tanggal or get_wib_now().strftime("%Y-%m-%d")
    absen_siswa = sb.table("binailmu_absensi_siswa").select("*").eq("tanggal", tgl).execute()
    absen_guru = sb.table("binailmu_absensi_guru").select("*").eq("tanggal", tgl).execute()
    return {
        "status": "success",
        "tanggal": tgl,
        "absensi_siswa": absen_siswa.data,
        "absensi_guru": absen_guru.data
    }
