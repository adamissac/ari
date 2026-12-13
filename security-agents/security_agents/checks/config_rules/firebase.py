from . import Config, Rule


def binding(config: Config) -> object:
    section = config.get("firestore")
    return section.get("rules") if isinstance(section, dict) else None


RULE = Rule(
    "firebase.firestore-rules-binding",
    "firebase.json",
    "medium",
    "This Firestore deployment has no rules file configured. Link a reviewed file so rule changes ship with the app. This says nothing about current access.",
    lambda c: isinstance(c.get("firestore"), dict) and binding(c) in (None, ""),
    '{"firestore":{"rules":"firestore.rules"}}',
    lambda c: isinstance(binding(c), str) and bool(str(binding(c)).strip()),
)
