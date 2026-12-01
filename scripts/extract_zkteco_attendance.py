#!/usr/bin/env python3
import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from time import sleep, time

from zk import ZK


def split_name(full_name):
    value = str(full_name or "").strip()
    if not value:
        return "", ""

    parts = value.split()
    if len(parts) == 1:
        return parts[0], ""

    if len(parts) >= 3:
        return " ".join(parts[:-2]), " ".join(parts[-2:])

    return parts[0], parts[1]


def serialize_user(user):
    user_id = str(getattr(user, "user_id", "") or "").strip()
    name = str(getattr(user, "name", "") or "").strip()
    first_name, last_name = split_name(name)

    return {
        "codigo": user_id,
        "nombre_completo": name,
        "nombre": first_name,
        "apellido": last_name,
        "numero_tarjeta": str(getattr(user, "card", "") or "").strip(),
    }


def serialize_attendance(record, users_by_code):
    timestamp = getattr(record, "timestamp", None)
    codigo = str(getattr(record, "user_id", "") or "").strip()
    user = users_by_code.get(codigo, {})

    status_val = getattr(record, "status", "")
    punch_val = getattr(record, "punch", "")

    return {
        "uid": getattr(record, "uid", ""),
        "codigo": codigo,
        "nombre": user.get("nombre", ""),
        "apellido": user.get("apellido", ""),
        "nombre_completo": user.get("nombre_completo", ""),
        "numero_tarjeta": user.get("numero_tarjeta", ""),
        "fecha_hora": timestamp.isoformat() if timestamp else "",
        "estado": str(punch_val if punch_val is not None and str(punch_val) != "255" and str(punch_val) != "" else (status_val if status_val is not None else "")),
        "punch": str(punch_val if punch_val is not None else ""),
        "verificacion": str(status_val if status_val is not None else ""),
    }


def read_clock(conn, zone):
    started = time()
    clock = conn.get_time()
    reference = datetime.fromtimestamp((started + time()) / 2, zone)
    offset = (clock.replace(tzinfo=zone) - reference).total_seconds()
    return {
        "device_time": clock.isoformat(timespec="seconds"),
        "checked_at": reference.isoformat(timespec="seconds"),
        "offset_seconds": round(offset, 1),
    }


def sync_clock(conn, offset):
    zone = timezone(timedelta(seconds=offset))
    try:
        clock = read_clock(conn, zone)
    except Exception:
        return {"status": "unavailable"}

    if abs(clock["offset_seconds"]) <= 3:
        return {**clock, "status": "in_sync"}

    try:
        # Algunos equipos aceptan el comando antes de aplicar el cambio.
        target = datetime.now(zone).replace(tzinfo=None, microsecond=0)
        if not conn.set_time(target):
            return {**clock, "status": "unverified"}
        for pause in (2, 2):
            sleep(pause)
            clock = read_clock(conn, zone)
            if abs(clock["offset_seconds"]) <= 3:
                return {**clock, "status": "adjusted"}
    except Exception:
        pass
    return {**clock, "status": "unverified"}


def main():
    parser = argparse.ArgumentParser(description="Extrae marcaciones desde un ZKTeco y las guarda en JSON")
    parser.add_argument("--ip", required=True)
    parser.add_argument("--port", type=int, default=4370)
    parser.add_argument("--password", default="0")
    parser.add_argument("--timeout", type=int, default=90)
    parser.add_argument("--socket-timeout", type=int, default=30)
    parser.add_argument("--output", required=True)
    parser.add_argument("--probe-only", action="store_true")
    parser.add_argument("--clock-offset", type=int)
    args = parser.parse_args()
    socket_timeout = max(1, min(args.socket_timeout, args.timeout))
    if args.probe_only:
        socket_timeout = min(5, socket_timeout)

    output_path = Path(args.output)
    password = int(str(args.password).strip() or "0")
    attempts = [
        {"force_udp": False, "ommit_ping": True},
        {"force_udp": True, "ommit_ping": True},
    ]

    errors = []

    for attempt in attempts:
        conn = None
        zk = None
        transport = "udp" if attempt["force_udp"] else "tcp"
        stage = "conexion"
        try:
            print(f"ZKTeco: conectando por {transport.upper()}", file=sys.stderr, flush=True)
            zk = ZK(
                args.ip,
                port=args.port,
                # La espera de red es independiente del plazo total controlado por PHP.
                timeout=socket_timeout,
                password=password,
                force_udp=attempt["force_udp"],
                ommit_ping=attempt["ommit_ping"],
            )
            conn = zk.connect()
            print(f"ZKTeco: sesión {transport.upper()} abierta", file=sys.stderr, flush=True)
            if not args.probe_only:
                stage = "usuarios"
                print("ZKTeco: leyendo usuarios", file=sys.stderr, flush=True)
            users = [] if args.probe_only else (conn.get_users() or [])
            users_by_code = {
                user["codigo"]: user
                for user in (serialize_user(item) for item in users)
                if user.get("codigo")
            }
            if not args.probe_only:
                stage = "marcaciones"
                print("ZKTeco: leyendo marcaciones", file=sys.stderr, flush=True)
            attendance = [] if args.probe_only else (conn.get_attendance() or [])
            rows = [] if args.probe_only else [serialize_attendance(item, users_by_code) for item in attendance]
            output_path.write_text(
                json.dumps(
                    {
                        "ok": True,
                        "message": "Sesion ZKTeco abierta correctamente" if args.probe_only else "Marcaciones extraidas correctamente",
                        "rows": rows,
                        "users_count": len(users_by_code),
                        "transport": "udp" if attempt["force_udp"] else "tcp",
                        "ommit_ping": attempt["ommit_ping"],
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            if args.clock_offset is not None:
                print("MARCACIONES_LISTAS", flush=True)
                try:
                    clock = sync_clock(conn, args.clock_offset)
                    output_path.with_suffix(".clock.json").write_text(json.dumps(clock), encoding="utf-8")
                except Exception:
                    print("ZKTeco: no se pudo registrar el estado del reloj", file=sys.stderr, flush=True)
            print("OK")
            return 0
        except Exception as exc:
            errors.append(
                {
                    "transport": "udp" if attempt["force_udp"] else "tcp",
                    "ommit_ping": attempt["ommit_ping"],
                    "error": str(exc),
                    "stage": stage,
                }
            )
        finally:
            if conn is not None:
                try:
                    conn.disconnect()
                except Exception:
                    pass
            # pyzk no cierra el socket si connect/disconnect falla.
            # No enviar CMD_EXIT cuando connect no confirmo una sesion propia.
            sock = getattr(zk, "_ZK__sock", None)
            if sock is not None:
                try:
                    sock.close()
                except Exception:
                    pass

    failed_read = next((error for error in reversed(errors) if error["stage"] != "conexion"), None)
    message = (
        "La sesion ZKTeco se abrio, pero no se pudo completar la lectura de "
        + failed_read["stage"]
        + ". Revisa el tiempo de espera de lectura y si otro programa esta consultando el reloj."
        if failed_read else (
            "No se pudo abrir una sesion ZKTeco con el equipo. "
            "Puede estar ocupado por otro programa, tener una contrasena de comunicacion distinta "
            "o un problema de red. No se puede confirmar una conexion externa desde este sistema."
        )
    )
    output_path.write_text(
        json.dumps(
            {
                "ok": False,
                "message": message,
                "attempts": errors,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(json.dumps({"ok": False, "attempts": errors}, ensure_ascii=False))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
