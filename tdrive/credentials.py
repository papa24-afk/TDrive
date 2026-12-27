import os
from typing import Optional

# Everyone uses their own Telegram application: TDrive asks for its api_id and api_hash on the sign-in screen and
# keeps them on that device. Never commit real values here. For development they can also come from the
# TDRIVE_API_ID and TDRIVE_API_HASH environment variables.
API_ID = 0
API_HASH = ""


def builtin() -> Optional[tuple[int, str]]:
    api_id = os.environ.get("TDRIVE_API_ID") or API_ID
    api_hash = os.environ.get("TDRIVE_API_HASH") or API_HASH
    try:
        api_id = int(api_id)
    except (TypeError, ValueError):
        return None
    if api_id and api_hash:
        return api_id, api_hash
    return None
