from . import Config, Rule


def limit(config: Config) -> int:
    auth = config.get("auth")
    rates = auth.get("rate_limit") if isinstance(auth, dict) else None
    value = rates.get("sign_in_sign_ups") if isinstance(rates, dict) else None
    return value if type(value) is int else 0


RULE = Rule(
    "supabase.auth-budget",
    "supabase/config.toml",
    "low",
    "The configured sign-in and signup budget exceeds 30 requests per IP per five minutes. Check shared networks before lowering it.",
    lambda c: limit(c) > 30,
    "[auth.rate_limit]\nsign_in_sign_ups = 30",
    lambda c: 0 < limit(c) <= 30,
)
