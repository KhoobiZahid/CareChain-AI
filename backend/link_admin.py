
from app.db import session
from app.models import User

db = session()

uid = "5NEweJMN9geuSw0G5ZR43m0"

try:
    user = db.query(User).filter(
        User.id == 6,
        User.email == "khoobi009@gmail.com"
    ).first()

    duplicate = db.query(User).filter(
        User.external_uid == uid,
        User.id != 6
    ).first()

    if user is None:
        print("ERROR: Admin account not found")
    elif user.role != "admin":
        print("ERROR: Account is not admin")
    elif duplicate:
        print("ERROR: Firebase UID belongs to another account")
    else:
        user.external_uid = uid
        db.commit()
        print("SUCCESS: Firebase account linked!")
        print("Email:", user.email)
        print("Role:", user.role)
        print("Firebase UID:", user.external_uid)

except Exception:
    db.rollback()
    raise
finally:
    db.close()
