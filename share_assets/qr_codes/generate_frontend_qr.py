from pathlib import Path

import qrcode
from PIL import Image


FRONTEND_URL = "https://rental-recommendation-frontend-774734021046.us-west1.run.app/"
OUTPUT_DIR = Path(__file__).resolve().parent
PNG_PATH = OUTPUT_DIR / "frontend_live_qr.png"
JPG_PATH = OUTPUT_DIR / "frontend_live_qr.jpg"


def build_qr_image(url: str) -> Image.Image:
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_H,
        box_size=12,
        border=4,
    )
    qr.add_data(url)
    qr.make(fit=True)
    return qr.make_image(fill_color="black", back_color="white").convert("RGB")


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    image = build_qr_image(FRONTEND_URL)
    image.save(PNG_PATH, format="PNG")
    image.save(JPG_PATH, format="JPEG", quality=95, optimize=True)
    print(f"Saved {PNG_PATH}")
    print(f"Saved {JPG_PATH}")


if __name__ == "__main__":
    main()
