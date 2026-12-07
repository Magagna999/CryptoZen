"""Identify cryptocurrency-related markets from Gamma tags first, then text."""
import re

# Tag slugs seen on live crypto events (verified against /events/keyset?tag_slug=crypto).
# NB: "cryptography" is deliberately NOT here — it is not a crypto-asset market.
CRYPTO_TAGS = {
    "crypto", "crypto-prices", "bitcoin", "ethereum", "solana", "xrp", "ripple", "dogecoin", "token-launch",
    "defi", "stablecoins", "memecoins", "altcoins", "nft", "airdrops", "hit-price", "fdv", "bnb", "cardano",
}

ASSETS = {
    "BTC": r"\b(bitcoin|btc)\b", "ETH": r"\b(ethereum|eth|ether)\b", "SOL": r"\b(solana)\b",
    "XRP": r"\b(xrp|ripple)\b", "DOGE": r"\b(dogecoin|doge)\b", "BNB": r"\bbnb\b", "ADA": r"\bcardano\b",
    "USDT": r"\b(tether|usdt)\b", "USDC": r"\busdc\b",
}
_ASSET_RE = {k: re.compile(v, re.I) for k, v in ASSETS.items()}
_GENERIC = re.compile(r"\b(crypto(currency|currencies)?|stablecoin|defi|memecoin|altcoin|coinbase|binance|nft|airdrop|token launch)\b", re.I)


def detect_assets(text: str) -> list[str]:
    return [a for a, rx in _ASSET_RE.items() if rx.search(text)]


def classify(question: str, event_title: str | None, tag_slugs: list[str]) -> tuple[bool, list[str]]:
    """Returns (is_crypto, detected asset symbols)."""
    text = f"{question} {event_title or ''}"
    assets = detect_assets(text)
    by_tag = bool(CRYPTO_TAGS & set(tag_slugs))
    return (by_tag or bool(assets) or bool(_GENERIC.search(text))), assets
