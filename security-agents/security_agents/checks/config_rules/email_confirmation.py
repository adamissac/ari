from . import Config, Rule


def confirmed(config: Config) -> object:
    auth = config.get("auth")
    email = auth.get("email") if isinstance(auth, dict) else None
    return email.get("enable_confirmations") if isinstance(email, dict) else None


RULE = Rule(
    "supabase.email-confirmation",
    "supabase/config.toml",
    "medium",
    "This configuration allows signup without confirming the email address. Check production settings before relying on email ownership.",
    lambda config: confirmed(config) is False,
    "[auth.email]\nenable_confirmations = true",
    lambda config: confirmed(config) is True,
)
