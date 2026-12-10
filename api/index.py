# --------------------------------------------------
        # B. AUTENTIKASI (LOGIN PIN & FACE RECOGNITION)
        # --------------------------------------------------
        elif action == "login":
            identifier = str(payload.get("email") or payload.get("username") or "").strip().lower()
            pin = str(payload.get("pin") or payload.get("password") or "").strip()

            res = supabase.table("users").select("*").execute()
            users = res.data or []
            matched = None

            for u in users:
                # Normalisasi key kolom menjadi huruf kecil semua agar cocok dengan Email/EMAIL/email
                u_low = {str(k).lower(): v for k, v in u.items()}

                u_email = str(u_low.get("email") or u_low.get("username") or "").strip().lower()
                u_nama = str(u_low.get("nama") or u_low.get("name") or "").strip().lower()
                u_id = str(u_low.get("id") or u_low.get("id_user") or "").strip().lower()

                if identifier and identifier in (u_email, u_nama, u_id):
                    raw_pin = u_low.get("pin") or u_low.get("password") or u_low.get("pin_hash") or ""
                    stored_pin = str(raw_pin).strip()
                    # Hilangkan .0 jika kolom PIN di database bertipe float/numeric
                    if stored_pin.endswith(".0"):
                        stored_pin = stored_pin[:-2]

                    if stored_pin == pin or stored_pin == hash_pin(pin):
                        matched = u_low
                        break

            if not matched:
                # Jika tabel users kosong, beri petunjuk yang jelas
                if len(users) == 0:
                    return {"ok": False, "message": "Tabel 'users' di Supabase masih kosong (0 baris)."}
                return {"ok": False, "message": "Email/Username atau PIN tidak sesuai!"}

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
