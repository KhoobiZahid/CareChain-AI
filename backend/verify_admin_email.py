
from app.firebase_auth import _get_app
from firebase_admin import auth

email = "khoobi009@gmail.com"

try:
    app = _get_app()
    user = auth.get_user_by_email(email, app=app)

    if user.uid != "5NEweJMN9geuSw0G5ZR43m0b7b53":
        raise ValueError("Firebase UID does not match the admin account")

    link = auth.generate_email_verification_link(email, app=app)

    print("\nEMAIL VERIFICATION LINK:")
    print(link)
    print("\nOpen this link in your browser to verify your email.")

except Exception as e:
    print("ERROR:", type(e).__name__, str(e))
