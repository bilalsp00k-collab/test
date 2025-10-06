import os
import smtplib
import ssl

try:
    from dotenv import load_dotenv
    load_dotenv()
except ModuleNotFoundError:
    pass

SMTP_HOST = os.getenv('SMTP_HOST', 'smtp.gmail.com')
SMTP_PORT = int(os.getenv('SMTP_PORT', '587'))
SMTP_USER = os.getenv('SMTP_USER')
SMTP_PASS = os.getenv('SMTP_PASS') 

if not SMTP_USER or not SMTP_PASS:
    raise SystemExit('SMTP_USER or SMTP_PASS not configured. Check your .env file.')

print(f'Trying to authenticate as {SMTP_USER} on {SMTP_HOST}:{SMTP_PORT} ...')

smtp = smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=15)
smtp.ehlo()
if os.getenv('SMTP_USE_TLS', 'true').lower() == 'true':
    smtp.starttls(context=ssl.create_default_context())

smtp.login(SMTP_USER, SMTP_PASS)
print('Login succeeded.')
smtp.quit()