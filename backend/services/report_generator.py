import csv
import io
import json
import logging
import os
import smtplib
import uuid
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

from backend.config import settings
from backend.database import AuditAction, db, write_audit_log

logger = logging.getLogger("uvicorn")

REPORT_DIR = "generated_reports"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def ensure_report_dir() -> None:
    os.makedirs(REPORT_DIR, exist_ok=True)


async def build_analytics_snapshot(days: int = 7) -> dict:
    since_iso = (utc_now() - timedelta(days=days)).isoformat()

    overview_rows = await db.execute(
        """
        SELECT
            (SELECT COUNT(*) FROM users WHERE role = 'santri' AND is_active = 1) AS total_santri,
            (SELECT COUNT(*) FROM mood_logs WHERE created_at >= ?) AS total_checkins,
            (SELECT COUNT(*) FROM chat_sessions WHERE created_at >= ?) AS total_sessions,
            (SELECT COUNT(*) FROM chat_sessions WHERE status = 'active') AS active_sessions,
            (SELECT COUNT(*) FROM escalations WHERE status IN ('pending', 'in_progress')) AS open_escalations
        """,
        [since_iso, since_iso],
    )
    overview = overview_rows[0] if overview_rows else {}

    trend_rows = await db.execute(
        """
        SELECT
            date(created_at) AS day,
            ROUND(AVG(CAST(score AS REAL)), 2) AS avg_score,
            COUNT(*) AS checkins
        FROM mood_logs
        WHERE created_at >= ?
        GROUP BY date(created_at)
        ORDER BY day ASC
        """,
        [since_iso],
    )

    heatmap_rows = await db.execute(
        """
        SELECT
            COALESCE(u.class_or_room, COALESCE(c.label, 'Belum dikategorikan')) AS bucket,
            ROUND(AVG(CAST(m.score AS REAL)), 2) AS avg_score,
            COUNT(*) AS total_logs
        FROM mood_logs m
        JOIN users u ON u.id = m.user_id
        LEFT JOIN cohorts c ON c.id = u.cohort_id
        WHERE m.created_at >= ?
        GROUP BY bucket
        ORDER BY avg_score ASC, total_logs DESC
        """,
        [since_iso],
    )

    case_rows = await db.execute(
        """
        SELECT status, COUNT(*) AS total
        FROM chat_sessions
        WHERE created_at >= ?
        GROUP BY status
        ORDER BY total DESC
        """,
        [since_iso],
    )

    alert_rows = await db.execute(
        """
        SELECT e.id, e.trigger_reason, e.notified_at, u.anonymous_id
        FROM escalations e
        JOIN users u ON u.id = e.user_id
        WHERE e.notified_at >= ?
        ORDER BY e.notified_at DESC
        LIMIT 10
        """,
        [since_iso],
    )

    return {
        "generated_at": utc_now().isoformat(),
        "period_days": days,
        "overview": overview,
        "trend": trend_rows,
        "heatmap": heatmap_rows,
        "cases": case_rows,
        "alerts": alert_rows,
    }


def _sanitize_csv_field(field: any) -> str:
    if not isinstance(field, str):
        field = str(field)
    if field and field[0] in ('=', '+', '-', '@', '\t', '\r'):
        return f"'{field}"
    return field

def snapshot_to_csv(snapshot: dict) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer)

    writer.writerow(["Section", "Label", "Value"])
    for key, value in snapshot["overview"].items():
        writer.writerow([_sanitize_csv_field(v) for v in ["overview", key, value]])

    writer.writerow([])
    writer.writerow(["trend_day", "avg_score", "checkins"])
    for row in snapshot["trend"]:
        writer.writerow([_sanitize_csv_field(v) for v in [row["day"], row["avg_score"], row["checkins"]]])

    writer.writerow([])
    writer.writerow(["heatmap_bucket", "avg_score", "total_logs"])
    for row in snapshot["heatmap"]:
        writer.writerow([_sanitize_csv_field(v) for v in [row["bucket"], row["avg_score"], row["total_logs"]]])

    writer.writerow([])
    writer.writerow(["alerts", "anonymous_id", "reason", "notified_at"])
    for row in snapshot["alerts"]:
        writer.writerow([_sanitize_csv_field(v) for v in ["alert", row["anonymous_id"], row["trigger_reason"], row["notified_at"]]])

    return buffer.getvalue().encode("utf-8")


def _escape_pdf_text(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace("(", "\\(")
        .replace(")", "\\)")
        .replace("\r", " ")
        .replace("\n", " ")
    )


def snapshot_to_pdf(snapshot: dict) -> bytes:
    lines = [
        f"{settings.app_name} - Laporan Mingguan",
        f"Dibuat: {snapshot['generated_at']}",
        f"Periode: {snapshot['period_days']} hari terakhir",
        "",
        "Ringkasan:",
    ]
    for key, value in snapshot["overview"].items():
        lines.append(f"- {key}: {value}")

    lines.append("")
    lines.append("Tren Mood:")
    for row in snapshot["trend"][:10]:
        lines.append(f"- {row['day']}: avg {row['avg_score']} dari {row['checkins']} check-in")

    lines.append("")
    lines.append("Red Flag Terbaru:")
    if snapshot["alerts"]:
        for row in snapshot["alerts"][:10]:
            lines.append(f"- {row['anonymous_id']}: {row['trigger_reason']}")
    else:
        lines.append("- Tidak ada red flag baru.")

    stream_lines = ["BT", "/F1 12 Tf", "50 780 Td", "14 TL"]
    first = True
    for line in lines:
        escaped = _escape_pdf_text(line[:110])
        if first:
            stream_lines.append(f"({escaped}) Tj")
            first = False
        else:
            stream_lines.append("T*")
            stream_lines.append(f"({escaped}) Tj")
    stream_lines.append("ET")
    stream = "\n".join(stream_lines).encode("latin-1", "replace")

    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream",
    ]

    pdf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, obj in enumerate(objects, start=1):
        offsets.append(len(pdf))
        pdf.extend(f"{index} 0 obj\n".encode())
        pdf.extend(obj)
        pdf.extend(b"\nendobj\n")

    xref_offset = len(pdf)
    pdf.extend(f"xref\n0 {len(objects) + 1}\n".encode())
    pdf.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        pdf.extend(f"{offset:010d} 00000 n \n".encode())

    pdf.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_offset}\n%%EOF"
        ).encode()
    )
    return bytes(pdf)


def save_snapshot_files(snapshot: dict) -> dict:
    ensure_report_dir()
    stamp = utc_now().strftime("%Y%m%d-%H%M%S")
    base_name = f"weekly-report-{stamp}"
    pdf_path = os.path.join(REPORT_DIR, f"{base_name}.pdf")
    json_path = os.path.join(REPORT_DIR, f"{base_name}.json")

    with open(pdf_path, "wb") as pdf_file:
        pdf_file.write(snapshot_to_pdf(snapshot))
    with open(json_path, "w", encoding="utf-8") as json_file:
        json.dump(snapshot, json_file, ensure_ascii=False, indent=2)

    return {"pdf_path": pdf_path, "json_path": json_path, "filename": f"{base_name}.pdf"}


def send_report_email(report_path: str) -> None:
    if not settings.email_alert_enabled:
        return
    if not settings.smtp_host or not settings.alert_recipient_email:
        logger.warning("Weekly report email dilewati karena SMTP/recipient belum lengkap.")
        return

    try:
        msg = EmailMessage()
        msg["Subject"] = f"[{settings.app_name}] Laporan Mingguan"
        msg["From"] = settings.smtp_user or "noreply@biliksantri.local"
        msg["To"] = settings.alert_recipient_email
        msg.set_content(
            f"Laporan mingguan {settings.app_name} telah dibuat.\n\nFile: {os.path.basename(report_path)}"
        )
        with open(report_path, "rb") as report_file:
            msg.add_attachment(
                report_file.read(),
                maintype="application",
                subtype="pdf",
                filename=os.path.basename(report_path),
            )

        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as server:
            server.starttls()
            if settings.smtp_user and settings.smtp_password:
                server.login(settings.smtp_user, settings.smtp_password)
            server.send_message(msg)
    except Exception as exc:
        logger.warning("Gagal mengirim weekly report email: %s", exc)


async def generate_and_store_weekly_report(actor_id: str = "SYSTEM") -> dict:
    snapshot = await build_analytics_snapshot(days=7)
    files = save_snapshot_files(snapshot)
    send_report_email(files["pdf_path"])
    await write_audit_log(
        {
            "id": str(uuid.uuid4()),
            "actor_id": actor_id,
            "action": AuditAction.EXPORT_REPORT,
            "target_id": files["filename"],
            "meta": json.dumps({"generated_at": snapshot["generated_at"]}),
            "ip_address": None,
            "created_at": utc_now().isoformat(),
        }
    )
    return {"snapshot": snapshot, **files}


def list_generated_reports() -> list[dict]:
    ensure_report_dir()
    reports: list[dict] = []
    for name in sorted(os.listdir(REPORT_DIR), reverse=True):
        if not name.endswith(".pdf"):
            continue
        path = os.path.join(REPORT_DIR, name)
        reports.append(
            {
                "filename": name,
                "path": path,
                "modified_at": datetime.fromtimestamp(os.path.getmtime(path), timezone.utc).isoformat(),
                "size_bytes": os.path.getsize(path),
            }
        )
    return reports
