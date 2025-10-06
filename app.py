import json
import os
import secrets
import re
import html
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Tuple

import smtplib
from email.message import EmailMessage
from email.utils import make_msgid

from flask import (
    Flask,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
    flash,
    send_from_directory,
    Response,
)
from werkzeug.exceptions import BadRequest

from db import (
    read_db_config,
    close_db,
    execute_query,
    execute_insert,
    select_all,
    select_one,
)

try:
    from dotenv import load_dotenv
    load_dotenv()
except ModuleNotFoundError:
    pass

SERVICE_LABELS = {
    "uitnodigingen": "Uitnodigingen en stationery",
    "bedankjes": "Handgemaakte bedankjes",
    "baby-geboorte": "Babyshower & geboortebedankjes",
    "tafel-styling": "Tafel styling kits",
    "workshop": "Workshop of team event",
    "anders": "Custom aanvraag"
}

BUDGET_LABELS = {
    "tot-250": "Tot EUR250",
    "250-750": "EUR250 - EUR750",
    "750-1500": "EUR750 - EUR1500",
    "1500-plus": "Meer dan EUR1500",
}

DELIVERY_LABELS = {
    "pending": "In behandeling",
    "sent": "E-mail verstuurd",
    "queued": "Opgeslagen",
    "failed": "Mislukt",
}

DEFAULT_INBOX_EMAIL = "imanesgiftatelier@gmail.com"
LOGO_PATH = Path(__file__).resolve().parent / "img" / "logo.jpg"
COMPANY_PHONE = "+31 6 12 34 56 78"
COMPANY_EMAIL = "imanesgiftatelier@gmail.com"
COMPANY_SOCIALS = {
    "Instagram": "https://www.instagram.com/imanesgiftatelier?utm_source=ig_web_button_share_sheet&igsh=ZDNlZDc0MzIxNw==",
    "TikTok": "https://www.tiktok.com/@imanesgiftatelier"
}

def _json_serial(value):
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)

app = Flask(__name__, static_folder=".", static_url_path="")
app.config["SECRET_KEY"] = os.getenv("SECRET_KEY", "iga-dev-secret")

try:
    app.config["MYSQL_CONFIG"] = read_db_config("instance/db.config")
except Exception as exc:  # pylint: disable=broad-except
    app.config["MYSQL_CONFIG"] = None
    print(f"MySQL configuratie niet geladen: {exc}")

app.teardown_appcontext(close_db)

ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "admin")


@app.before_request
def require_auth_for_admin():
    if request.path.startswith("/admin"):
        auth = request.authorization
        if not auth or auth.username != "admin" or auth.password != ADMIN_PASSWORD:
            return Response(
                "Unauthorized",
                401,
                {"WWW-Authenticate": 'Basic realm="Admin"'}
            )


def db_available() -> bool:
    return bool(app.config.get("MYSQL_CONFIG"))


def ensure_schema() -> None:
    if not db_available():
        return
    create_table = (
        """
        CREATE TABLE IF NOT EXISTS inquiries (
            id INT AUTO_INCREMENT PRIMARY KEY,
            reference VARCHAR(16) NOT NULL UNIQUE,
            name VARCHAR(120) NOT NULL,
            email VARCHAR(190) NOT NULL,
            phone VARCHAR(80) NOT NULL,
            street VARCHAR(180) NULL,
            city VARCHAR(120) NULL,
            postcode VARCHAR(30) NULL,
            service VARCHAR(120) NOT NULL,
            event_date DATE NULL,
            budget VARCHAR(50),
            message TEXT,
            wants_updates TINYINT(1) DEFAULT 0,
            submitted_at DATETIME NOT NULL,
            delivery_status VARCHAR(20) DEFAULT 'pending',
            delivery_note TEXT
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """
    )
    execute_query(create_table)

    columns_to_add = [
        ("street", "VARCHAR(180) NULL AFTER phone"),
        ("city", "VARCHAR(120) NULL AFTER street"),
        ("postcode", "VARCHAR(30) NULL AFTER city"),
        ("archived", "TINYINT(1) DEFAULT 0"),
    ]
    for column_name, column_def in columns_to_add:
        exists = select_one("SELECT COUNT(*) as cnt FROM information_schema.columns WHERE table_schema = 'testDB' AND table_name = 'inquiries' AND column_name = %s", (column_name,))
        if exists and exists['cnt'] == 0:
            try:
                execute_query(f"ALTER TABLE inquiries ADD COLUMN {column_name} {column_def}")
            except Exception:
                pass


with app.app_context():
    ensure_schema()


@app.after_request
def add_default_headers(response):
    response.headers.setdefault("Cache-Control", "no-store")
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    return response


@app.route("/")
def home():
    return render_template("home.html", active_page="home", form={})


@app.route("/services")
def services():
    return render_template("services.html", active_page="services")


@app.route("/gallery")
def gallery():
    return render_template("gallery.html", active_page="gallery")


@app.route("/contact")
def contact():
    return render_template(
        "contact.html",
        active_page="contact",
        form_errors={},
        form_data={}
    )


@app.route("/request", methods=["POST"])
def submit_request():
    payload = request.form.to_dict()
    if "updates" in payload:
        payload["updates"] = True
    success, result = handle_inquiry(payload)

    if not success:
        errors = result.get("errors", {})
        general_error = errors.pop("database", None)
        if general_error:
            flash(general_error, "error")
        status_code = 400 if errors else 500
        return (
            render_template(
                "contact.html",
                active_page="contact",
                form_errors=errors,
                form_data=payload,
            ),
            status_code,
        )

    flash("Bedankt voor je vertrouwen. We sturen snel een voorstel.", "success")
    return redirect(url_for("confirmation", ref=result["reference"]))


@app.route("/confirmation")
def confirmation():
    reference = request.args.get("ref")
    inquiry = None
    if reference and db_available():
        record = fetch_inquiry_by_reference(reference)
        if record:
            inquiry = decorate_inquiry(record)
    return render_template("confirmation.html", inquiry=inquiry, active_page="contact")


@app.route("/admin/inquiries")
def admin_inquiries():
    inquiries = []
    if db_available():
        rows = fetch_all_inquiries()
        inquiries = [decorate_inquiry(row) for row in rows]
    return render_template("admin/inquiries.html", inquiries=inquiries, active_page=None)


@app.route("/admin/inquiries/<int:inquiry_id>/archive", methods=["POST"])
def archive_inquiry(inquiry_id):
    if not db_available():
        flash("Database not available", "error")
        return redirect(url_for("admin_inquiries"))
    execute_query("UPDATE inquiries SET archived=1 WHERE id=%s", (inquiry_id,))
    flash("Inquiry archived", "success")
    return redirect(url_for("admin_inquiries"))


@app.route("/api/health")
def healthcheck():
    return jsonify({"status": "ok", "timestamp": datetime.utcnow().isoformat() + "Z"})


@app.route("/api/inquiries", methods=["POST"])
def api_create_inquiry():
    try:
        payload = request.get_json(force=True)
    except BadRequest as exc:
        raise BadRequest("Invalid JSON payload") from exc

    success, result = handle_inquiry(payload)
    if not success:
        return jsonify({"status": "error", "errors": result.get("errors", {})}), 400

    return jsonify({
        "status": "ok",
        "reference": result["reference"],
        "redirectUrl": url_for("confirmation", ref=result["reference"]),
        "delivery": result.get("delivery"),
    })


@app.route("/style.css")
def stylesheet():
    return send_from_directory(app.static_folder, "style.css")


@app.route("/script.js")
def script():
    return send_from_directory(app.static_folder, "script.js")


def handle_inquiry(raw_payload: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
    errors = validate_payload(raw_payload)
    if errors:
        return False, {"errors": errors}

    normalized = normalise_payload(raw_payload)

    inquiry_id = store_inquiry(normalized)
    normalized["id"] = inquiry_id

    delivered, note = dispatch_inquiry(normalized)
    normalized["delivery"] = delivered
    normalized["delivery_note"] = note
    update_delivery_status(normalized.get("id"), delivered, note)

    return True, normalized


def validate_payload(data: Dict[str, Any]) -> Dict[str, str]:
    errors: Dict[str, str] = {}

    if not isinstance(data, dict):
        return {"payload": "Payload must be a JSON object."}

    required_fields = {
        "name": "Naam is verplicht.",
        "email": "E-mailadres is verplicht.",
        "phone": "Telefoonnummer is verplicht.",
        "service": "Geef aan waarvoor je een verzoek doet.",
        "message": "Vertel iets over jouw moment."
    }
    for field, message in required_fields.items():
        value = data.get(field)
        if not isinstance(value, str) or not value.strip():
            errors[field] = message

    email = (data.get("email") or "").strip()
    if email and "@" not in email:
        errors["email"] = "Dit lijkt geen geldig e-mailadres."

    phone = (data.get("phone") or "").strip()
    digits = "".join(ch for ch in phone if ch.isdigit())
    if phone and len(digits) < 8:
        errors["phone"] = "Vul een geldig telefoonnummer in."

    service = (data.get("service") or "").strip()
    if service and service not in SERVICE_LABELS:
        errors["service"] = "Kies een van de beschikbare opties."

    street = (data.get("street") or "").strip()
    if street and len(street) < 3:
        errors["street"] = "Vul een straat en huisnummer in."

    city = (data.get("city") or "").strip()
    if city and len(city) < 2:
        errors["city"] = "Vul een plaatsnaam in."

    postcode = (data.get("postcode") or "").strip().upper()
    if postcode and not re.match(r"^[0-9]{4}\s?[A-Z]{2}$", postcode):
        errors["postcode"] = "Gebruik een Nederlandse postcode (1234 AB)."

    return errors


def normalise_payload(data: Dict[str, Any]) -> Dict[str, Any]:
    now = datetime.utcnow()
    event_date_str = data.get("eventDate") or data.get("event_date")
    event_date = None
    if event_date_str:
        try:
            event_date = datetime.strptime(event_date_str, "%Y-%m-%d").date()
        except ValueError:
            event_date = None

    wants_updates = False
    raw_updates = data.get("wantsUpdates") or data.get("updates") or data.get("updates[]")
    if isinstance(raw_updates, str):
        wants_updates = raw_updates.lower() in {"true", "1", "on", "yes"}
    elif isinstance(raw_updates, bool):
        wants_updates = raw_updates

    reference = data.get("reference") or generate_reference()

    name = (data.get("name") or "").strip()[:120]
    email = (data.get("email") or "").strip()[:190]
    phone = (data.get("phone") or "").strip()[:80]
    street = (data.get("street") or "").strip()[:180]
    city = (data.get("city") or "").strip()[:120]
    postcode = (data.get("postcode") or "").strip().upper()
    if postcode:
        compact = postcode.replace(" ", "")
        if len(compact) == 6 and compact[:4].isdigit() and compact[4:].isalpha():
            postcode = f"{compact[:4]} {compact[4:]}"
        if len(postcode) > 30:
            postcode = postcode[:30]

    service = (data.get("service") or "").strip()
    if service and service not in SERVICE_LABELS:
        service = service[:120]

    budget = (data.get("budget") or "").strip()
    if budget and budget not in BUDGET_LABELS:
        budget = budget[:50]

    message = (data.get("message") or "").strip()
    if len(message) > 4000:
        message = message[:4000]

    return {
        "reference": reference,
        "name": name,
        "email": email,
        "phone": phone,
        "street": street,
        "city": city,
        "postcode": postcode,
        "service": service,
        "event_date": event_date,
        "budget": budget,
        "message": message,
        "wants_updates": wants_updates,
        "submitted_at": now,
        "submittedAt": now.isoformat() + "Z",
        "page": data.get("page") or request.headers.get("Referer"),
    }


def build_address_line(street: str | None, postcode: str | None, city: str | None) -> str | None:
    parts: list[str] = []
    if street:
        parts.append(str(street))
    location = " ".join(part for part in [postcode, city] if part)
    if location:
        parts.append(location)
    if not parts:
        return None
    return ", ".join(parts)


def generate_reference() -> str:
    token = secrets.token_hex(3).upper()
    return f"IGA-{token}"


def store_inquiry(data: Dict[str, Any]) -> int | None:
    if not db_available():
        log_inquiry(data, reason='database not configured')
        return None

    query = (
        """
        INSERT INTO inquiries
        (reference, name, email, phone, street, city, postcode, service, event_date, budget, message, wants_updates, submitted_at, delivery_status)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """
    )
    values = (
        data["reference"],
        data["name"],
        data["email"],
        data["phone"],
        data.get("street") or None,
        data.get("city") or None,
        data.get("postcode") or None,
        data["service"],
        data["event_date"],
        data["budget"] or None,
        data["message"],
        1 if data["wants_updates"] else 0,
        data["submitted_at"],
        "pending",
    )
    try:
        return execute_insert(query, values)
    except Exception as exc:  # pylint: disable=broad-except
        log_inquiry(data, reason=f'database error: {exc}')
        return None


def update_delivery_status(inquiry_id: int | None, delivered: bool, note: str | None) -> None:
    if not inquiry_id or not db_available():
        return
    status = "sent" if delivered else "queued"
    query = "UPDATE inquiries SET delivery_status=%s, delivery_note=%s WHERE id=%s"
    execute_query(query, (status, note, inquiry_id))


def fetch_inquiry_by_reference(reference: str):
    return select_one("SELECT * FROM inquiries WHERE reference=%s", (reference,))


def fetch_all_inquiries():
    return select_all("SELECT * FROM inquiries WHERE archived=0 ORDER BY submitted_at DESC") or []


def decorate_inquiry(record: Dict[str, Any]) -> Dict[str, Any]:
    event_date = record.get("event_date")
    submitted = record.get("submitted_at")
    delivery_status = (record.get("delivery_status") or "pending").lower()
    street = record.get("street")
    city = record.get("city")
    postcode = record.get("postcode")
    address_line = build_address_line(street, postcode, city)
    return {
        "id": record.get("id"),
        "reference": record.get("reference"),
        "name": record.get("name"),
        "email": record.get("email"),
        "phone": record.get("phone"),
        "street": street,
        "city": city,
        "postcode": postcode,
        "address_line": address_line,
        "service": record.get("service"),
        "service_label": SERVICE_LABELS.get(record.get("service"), record.get("service")),
        "event_date": event_date.strftime("%d-%m-%Y") if hasattr(event_date, "strftime") else None,
        "budget": record.get("budget"),
        "budget_label": BUDGET_LABELS.get(record.get("budget"), record.get("budget") or "Niet opgegeven"),
        "message": record.get("message"),
        "wants_updates": bool(record.get("wants_updates")),
        "submitted_at": submitted.strftime("%d-%m-%Y %H:%M") if hasattr(submitted, "strftime") else record.get("submitted_at"),
        "delivery_status": delivery_status,
        "delivery_status_label": DELIVERY_LABELS.get(delivery_status, delivery_status.title()),
        "delivery_note": record.get("delivery_note"),
    }


def format_display_date(value: Any) -> str:
    if hasattr(value, 'strftime'):
        return value.strftime('%d-%m-%Y')
    if value:
        return str(value)
    return 'Niet opgegeven'


def format_submitted_timestamp(value: Any) -> str:
    if hasattr(value, 'strftime'):
        return value.strftime('%d-%m-%Y %H:%M')
    if value:
        return str(value)
    return '-'


def prepare_email_content(payload: Dict[str, Any], *, audience: str) -> tuple[str, str, tuple[str, bytes, str] | None]:
    logo_cid: str | None = None
    logo_bytes: bytes | None = None
    logo_subtype: str | None = None
    if LOGO_PATH.exists():
        try:
            logo_bytes = LOGO_PATH.read_bytes()
            logo_subtype = LOGO_PATH.suffix.lstrip('.').lower() or 'jpeg'
            if logo_subtype == 'jpg':
                logo_subtype = 'jpeg'
            logo_cid = make_msgid('iga-logo')
        except OSError:
            logo_cid = None
            logo_bytes = None
            logo_subtype = None
    logo_ref = logo_cid[1:-1] if logo_cid else None

    name = (payload.get('name') or '').strip()
    display_name = name or 'Relatie'
    first_name = name.split()[0] if name else 'Relatie'
    email = (payload.get('email') or '').strip() or '-'
    phone = (payload.get('phone') or '').strip() or '-'
    service_key = payload.get('service')
    service_label = SERVICE_LABELS.get(service_key, service_key or 'Aanvraag')
    event_display = format_display_date(payload.get('event_date'))
    budget_key = payload.get('budget') or ''
    budget_label = BUDGET_LABELS.get(budget_key, budget_key or 'Niet opgegeven')
    wants_updates = 'Ja' if payload.get('wants_updates') else 'Nee'
    reference = payload.get('reference') or '-'
    submitted_display = format_submitted_timestamp(payload.get('submittedAt') or payload.get('submitted_at'))
    address_line = build_address_line(payload.get('street'), payload.get('postcode'), payload.get('city')) or 'Niet opgegeven'
    source_page = payload.get('page') or '-'
    message_value = payload.get('message') or '-'
    message_html = html.escape(message_value).replace('\\r\\n', '<br>').replace('\\n', '<br>')

    social_plain = ' | '.join(f"{label}: {url}" for label, url in COMPANY_SOCIALS.items())
    social_html = ''.join(
        f'<a href="{html.escape(url)}" style="display:inline-block;margin-right:12px;color:#4d2f6a;text-decoration:none;font-weight:600;">{html.escape(label)}</a>'
        for label, url in COMPANY_SOCIALS.items()
    )

    logo_html = ''
    if logo_ref:
        logo_html = f'<img src="cid:{logo_ref}" alt="Imanes Gift Atelier" style="max-width:140px;width:100%;display:block;margin:0 auto 24px;border-radius:18px;" />'

    summary_rows = f"""<tr><td style='padding:6px 0;font-weight:600;color:#4d2f6a;'>Naam</td><td style='padding:6px 0;color:#2b2333;'>{html.escape(display_name)}</td></tr>
<tr><td style='padding:6px 0;font-weight:600;color:#4d2f6a;'>E-mail</td><td style='padding:6px 0;color:#2b2333;'>{html.escape(email)}</td></tr>
<tr><td style='padding:6px 0;font-weight:600;color:#4d2f6a;'>Telefoon</td><td style='padding:6px 0;color:#2b2333;'>{html.escape(phone)}</td></tr>
<tr><td style='padding:6px 0;font-weight:600;color:#4d2f6a;'>Adres</td><td style='padding:6px 0;color:#2b2333;'>{html.escape(address_line)}</td></tr>
<tr><td style='padding:6px 0;font-weight:600;color:#4d2f6a;'>Aanvraag</td><td style='padding:6px 0;color:#2b2333;'>{html.escape(service_label)}</td></tr>
<tr><td style='padding:6px 0;font-weight:600;color:#4d2f6a;'>Datum/periode</td><td style='padding:6px 0;color:#2b2333;'>{html.escape(event_display)}</td></tr>
<tr><td style='padding:6px 0;font-weight:600;color:#4d2f6a;'>Budget</td><td style='padding:6px 0;color:#2b2333;'>{html.escape(budget_label)}</td></tr>
<tr><td style='padding:6px 0;font-weight:600;color:#4d2f6a;'>Updates gewenst</td><td style='padding:6px 0;color:#2b2333;'>{html.escape(wants_updates)}</td></tr>
<tr><td style='padding:6px 0;font-weight:600;color:#4d2f6a;'>Referentie</td><td style='padding:6px 0;color:#2b2333;'>{html.escape(reference)}</td></tr>
<tr><td style='padding:6px 0;font-weight:600;color:#4d2f6a;'>Verstuurd op</td><td style='padding:6px 0;color:#2b2333;'>{html.escape(submitted_display)}</td></tr>
<tr><td style='padding:6px 0;font-weight:600;color:#4d2f6a;'>Bronpagina</td><td style='padding:6px 0;color:#2b2333;'>{html.escape(source_page)}</td></tr>"""

    if audience == 'customer':
        plain_lines = [
            f"Beste {first_name},",
            '',
            'Bedankt voor je aanvraag bij Imanes Gift Atelier. We hebben je verzoek ontvangen en nemen binnen 48 uur contact met je op.',
            'Hieronder vind je een korte samenvatting van de informatie die je met ons deelde:',
            '',
            f"Referentie: {reference}",
            f"Aanvraag: {service_label}",
            f"Datum/periode: {event_display}",
            f"Budget: {budget_label}",
            f"Adres: {address_line}",
            f"Telefoon: {phone}",
            f"E-mail: {email}",
            '',
            'Bericht:',
            message_value,
            '',
            'Je kunt ons bereiken via:',
            f"E-mail: {COMPANY_EMAIL}",
            f"Telefoon: {COMPANY_PHONE}",
            social_plain,
            '',
            'Met warme groet,',
            'Imane',
            'Imanes Gift Atelier',
        ]
        html_body = f"""<!DOCTYPE html>
<html lang='nl'><head><meta charset='utf-8'><title>Bevestiging aanvraag</title></head>
<body style='margin:0;background:#f7f4f0;font-family: "Manrope", "Helvetica Neue", Arial, sans-serif;'>
  <table role='presentation' width='100%' cellpadding='0' cellspacing='0' style='margin:0;padding:32px 0;'>
    <tr>
      <td align='center'>
        <table role='presentation' width='100%' cellpadding='0' cellspacing='0' style='max-width:640px;background:#ffffff;border-radius:24px;padding:40px 44px;box-shadow:0 18px 48px rgba(18,12,31,0.12);'>
          <tr><td style='text-align:center;'>{logo_html}
            <h1 style='margin:0 0 12px;font-size:28px;color:#24112f;'>Bedankt voor je aanvraag</h1>
            <p style='margin:0 0 24px;font-size:16px;color:#433a4e;'>Beste {html.escape(first_name)}, we hebben je aanvraag ontvangen en nemen binnen 48 uur contact met je op met een voorstel en planning.</p>
          </td></tr>
          <tr><td>
            <table role='presentation' width='100%' cellpadding='0' cellspacing='0' style='border-collapse:collapse;'>
              {summary_rows}
            </table>
          </td></tr>
          <tr><td style='padding-top:24px;'>
            <h2 style='margin:0 0 12px;font-size:18px;color:#24112f;'>Jouw bericht</h2>
            <p style='margin:0;font-size:15px;line-height:1.6;color:#2b2333;'>{message_html}</p>
          </td></tr>
          <tr><td style='padding-top:32px;text-align:center;'>
            <p style='margin:0 0 12px;font-size:14px;color:#24112f;font-weight:600;'>Contact</p>
            <p style='margin:0;font-size:14px;color:#433a4e;'>E-mail: <a href='mailto:{COMPANY_EMAIL}' style='color:#4d2f6a;text-decoration:none;'>{COMPANY_EMAIL}</a> &nbsp;|&nbsp; Tel: <a href='tel:{COMPANY_PHONE}' style='color:#4d2f6a;text-decoration:none;'>{COMPANY_PHONE}</a></p>
            <div style='margin-top:16px;'>{social_html}</div>
          </td></tr>
        </table>
      </td>
    </tr>
  </table>
</body></html>"""
    else:
        plain_lines = [
            'Er is een nieuwe aanvraag binnengekomen via imanesatelier.nl:',
            '',
            f"Referentie: {reference}",
            f"Naam: {display_name}",
            f"E-mail: {email}",
            f"Telefoon: {phone}",
            f"Adres: {address_line}",
            f"Aanvraag: {service_label}",
            f"Datum/periode: {event_display}",
            f"Budget: {budget_label}",
            f"Updates gewenst: {wants_updates}",
            f"Pagina: {source_page}",
            f"Verstuurd op: {submitted_display}",
            '',
            'Bericht:',
            message_value,
            '',
            'Socials:',
            social_plain,
        ]
        html_body = f"""<!DOCTYPE html>
<html lang='nl'><head><meta charset='utf-8'><title>Nieuwe aanvraag</title></head>
<body style='margin:0;background:#f1edf6;font-family: "Manrope", "Helvetica Neue", Arial, sans-serif;'>
  <table role='presentation' width='100%' cellpadding='0' cellspacing='0' style='margin:0;padding:32px 0;'>
    <tr>
      <td align='center'>
        <table role='presentation' width='100%' cellpadding='0' cellspacing='0' style='max-width:720px;background:#ffffff;border-radius:24px;padding:40px 44px;box-shadow:0 22px 60px rgba(18,12,31,0.12);'>
          <tr><td style='text-align:center;'>{logo_html}<h1 style='margin:0 0 12px;font-size:30px;color:#24112f;'>Nieuwe aanvraag ontvangen</h1>
            <p style='margin:0 0 24px;font-size:16px;color:#433a4e;'>Er staat een nieuw verzoek klaar om op te pakken. Hieronder vind je de details.</p>
          </td></tr>
          <tr><td>
            <table role='presentation' width='100%' cellpadding='0' cellspacing='0' style='border-collapse:collapse;'>
              {summary_rows}
            </table>
          </td></tr>
          <tr><td style='padding-top:24px;'>
            <h2 style='margin:0 0 12px;font-size:18px;color:#24112f;'>Bericht</h2>
            <p style='margin:0;font-size:15px;line-height:1.6;color:#2b2333;'>{message_html}</p>
          </td></tr>
          <tr><td style='padding-top:28px;border-top:1px solid rgba(36,17,47,0.08);margin-top:24px;'>
            <p style='margin:18px 0 6px;font-size:14px;color:#24112f;font-weight:600;'>Contact & socials</p>
            <p style='margin:0;font-size:14px;color:#433a4e;'>E-mail: <a href='mailto:{COMPANY_EMAIL}' style='color:#4d2f6a;text-decoration:none;'>{COMPANY_EMAIL}</a> &nbsp;|&nbsp; Tel: <a href='tel:{COMPANY_PHONE}' style='color:#4d2f6a;text-decoration:none;'>{COMPANY_PHONE}</a></p>
            <div style='margin-top:14px;'>{social_html}</div>
          </td></tr>
        </table>
      </td>
    </tr>
  </table>
</body></html>"""

    plain_text = '\n'.join(plain_lines)
    logo_asset = (logo_cid, logo_bytes, logo_subtype) if logo_cid and logo_bytes and logo_subtype else None
    return plain_text, html_body, logo_asset


def create_email_message(subject: str, from_email: str, to_email: str, *, reply_to: str | None = None, plain_text: str = '', html_text: str | None = None, logo_asset: tuple[str, bytes, str] | None = None) -> EmailMessage:
    message = EmailMessage()
    message['Subject'] = subject
    message['From'] = from_email
    message['To'] = to_email
    if reply_to:
        message['Reply-To'] = reply_to
    message.set_content(plain_text or '')
    if html_text:
        message.add_alternative(html_text, subtype='html')
        if logo_asset:
            logo_cid, logo_bytes, logo_subtype = logo_asset
            html_part = message.get_body(preferencelist=('html',))
            if html_part:
                html_part.add_related(logo_bytes, maintype='image', subtype=logo_subtype, cid=logo_cid)
    return message


def send_email_message(message: EmailMessage, host: str, port: int, use_tls: bool, use_ssl: bool, username: str | None, password: str | None) -> None:
    if use_ssl:
        with smtplib.SMTP_SSL(host, port) as server:
            if username and password:
                server.login(username, password)
            server.send_message(message)
    else:
        with smtplib.SMTP(host, port) as server:
            server.ehlo()
            if use_tls:
                server.starttls()
            if username and password:
                server.login(username, password)
            server.send_message(message)


def dispatch_inquiry(payload: Dict[str, Any]) -> Tuple[bool, str | None]:
    smtp_host = os.getenv('SMTP_HOST') or 'smtp.gmail.com'
    inbox_email = os.getenv('INBOX_EMAIL') or os.getenv('DEST_EMAIL') or os.getenv('SMTP_USER') or DEFAULT_INBOX_EMAIL
    smtp_user = os.getenv('SMTP_USER')
    smtp_pass = os.getenv('SMTP_PASS')
    smtp_port = int(os.getenv('SMTP_PORT', '587'))
    use_tls = os.getenv('SMTP_USE_TLS', 'true').lower() == 'true'
    use_ssl = os.getenv('SMTP_USE_SSL', 'false').lower() == 'true'
    from_email = os.getenv('FROM_EMAIL') or smtp_user or inbox_email or DEFAULT_INBOX_EMAIL

    if not smtp_host or not inbox_email or not from_email:
        log_inquiry(payload, reason='SMTP configuration incomplete')
        return False, 'SMTP configuration incomplete'

    service_label = SERVICE_LABELS.get(payload.get('service'), payload.get('service') or 'Aanvraag')
    requester = (payload.get('name') or 'Relatie').strip() or 'Relatie'
    company_plain, company_html, company_logo = prepare_email_content(payload, audience='internal')
    company_message = create_email_message(
        subject=f"Nieuwe aanvraag | {requester} - {service_label}",
        from_email=from_email,
        to_email=inbox_email,
        reply_to=(payload.get('email') or '').strip() or None,
        plain_text=company_plain,
        html_text=company_html,
        logo_asset=company_logo,
    )

    try:
        send_email_message(company_message, smtp_host, smtp_port, use_tls, use_ssl, smtp_user, smtp_pass)
        note_parts = ['Verzonden']
        customer_email = (payload.get('email') or '').strip()
        if customer_email:
            confirm_plain, confirm_html, confirm_logo = prepare_email_content(payload, audience='customer')
            reference = payload.get('reference') or ''
            confirm_subject = f"We hebben je aanvraag ontvangen ? {reference}" if reference else 'We hebben je aanvraag ontvangen'
            confirmation_message = create_email_message(
                subject=confirm_subject,
                from_email=from_email,
                to_email=customer_email,
                plain_text=confirm_plain,
                html_text=confirm_html,
                logo_asset=confirm_logo,
            )
            try:
                send_email_message(confirmation_message, smtp_host, smtp_port, use_tls, use_ssl, smtp_user, smtp_pass)
                note_parts.append('Bevestiging verzonden')
            except Exception as confirm_exc:  # pylint: disable=broad-except
                log_inquiry(payload, reason=f'confirmation error: {confirm_exc}')
                note_parts.append('Bevestiging niet verzonden')
        return True, ' | '.join(note_parts)
    except Exception as exc:  # pylint: disable=broad-except
        log_inquiry(payload, reason=str(exc))
        return False, str(exc)


def log_inquiry(payload: Dict[str, Any], *, reason: str | None = None) -> None:
    log_dir = Path("data")
    log_dir.mkdir(exist_ok=True)
    log_entry = {
        "loggedAt": datetime.utcnow().isoformat() + "Z",
        "reason": reason,
        "payload": payload,
    }
    log_file = log_dir / "inquiries.log"
    with log_file.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(log_entry, ensure_ascii=False, default=_json_serial) + "\n")


if __name__ == "__main__":
    port = int(os.getenv("PORT", "5000"))
    debug = os.getenv("FLASK_DEBUG", "false").lower() == "true"
    app.run(host="0.0.0.0", port=port, debug=debug)






