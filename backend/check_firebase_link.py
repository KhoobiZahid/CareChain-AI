
from app.firebase_auth import _get_app
from firebase_admin import auth
from app.db import session
from app.models import User

email = "khoobi009@gmail.com"

try:
    app = _get_app()
    firebase_user = auth.get_user_by_email(email, app=app)

    db = session()
    local_user = db.query(User).filter(User.email == email).first()

    print("\n--- FIREBASE ACCOUNT ---")
    print("Firebase UID:", firebase_user.uid)
    print("Email verified:", firebase_user.email_verified)

    print("\n--- CARECHAIN DATABASE ---")
    if local_user:
        print("User ID:", local_user.id)
        print("Email:", local_user.email)
        print("Role:", local_user.role)
        print("Stored external UID:", local_user.external_uid)
        print("Active:", local_user.is_active)
        print("UID MATCH:", local_user.external_uid == firebase_user.uid)
    else:
        print("Local account not found")

    db.close()

except Exception as e:
    print("DIAGNOSTIC ERROR:", type(e).__name__, str(e))
