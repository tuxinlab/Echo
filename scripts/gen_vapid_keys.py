"""生成 VAPID 密钥对(T21 Web Push): 输出贴进 config.yaml 的 webpush 段.

uv run python scripts/gen_vapid_keys.py
"""
import base64

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec


def b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def main() -> None:
    priv = ec.generate_private_key(ec.SECP256R1())
    private_b64 = b64url(priv.private_numbers().private_value.to_bytes(32, "big"))
    public_b64 = b64url(priv.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint))
    print("贴进 config.yaml 的 webpush 段:\n")
    print("webpush:")
    print("  enabled: true")
    print(f'  public_key: "{public_b64}"')
    print(f'  private_key: "{private_b64}"')
    print('  subject: "mailto:you@example.com"')


if __name__ == "__main__":
    main()
