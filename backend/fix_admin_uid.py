
from app.db import session
from app.models import User

correct_uid = "5NEweJMN9geuSw0G5ZR43m0b7b53"

db = session()

try:
    user = db.query(User).filter(
        User.id == 6,
        User.email == "khoobi009@gmail.com"
    ).first()

    duplicate = db.query(User).filter(
        User.external_uid == correct_uid,
        User.id != 6
    ).first()

    if not user or user.role != "admin":
        print("ERROR: Existing admin account not found")
    elif duplicate:
        print("ERROR: UID already belongs to another account")
    else:
        user.external_uid = correct_uid
        db.commit()
        print("SUCCESS: Admin Firebase UID corrected!")
        print("Email:", user.email)
        print("Role:", user.role)
        print("UID:", user.external_uid)

except Exception:
    db.rollback()
    raise
finally:
    db.close()
