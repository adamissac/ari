"""Synthetic English questions only. The test sentences are never used for fitting."""

LABELS = ("guest_read", "guest_edit", "own_read", "own_edit", "other_read", "other_edit", "unknown")


def training():
    for who in (
        "a stranger",
        "someone signed out",
        "a guest",
        "an anonymous visitor",
        "the public",
        "anyone without logging in",
    ):
        for i, verbs in enumerate(
            (("read", "see", "view", "look at"), ("change", "edit", "update", "modify"))
        ):
            for verb in verbs:
                for obj in ("notes", "my data", "records", "rows"):
                    yield f"can {who} {verb} {obj}", i
                    yield f"could {who} still {verb} {obj} after the fix", i
    for who, own in (
        ("a user", "their own"),
        ("I", "my own"),
        ("an owner", "their"),
        ("a member", "their own"),
    ):
        for j, obj in enumerate((own, "another user's", "someone else's", "other people's")):
            for i, verbs in enumerate(
                (("read", "see", "view", "access"), ("edit", "change", "update", "modify"))
            ):
                for verb in verbs:
                    for noun in ("notes", "records", "data", "rows"):
                        yield f"can {who} {verb} {obj} {noun}", 2 + 2 * int(j > 0) + i
    for action in ("delete", "add", "create", "insert", "share", "download", "remove", "export"):
        for who in ("a stranger", "a user", "I", "a member"):
            for obj in ("notes", "someone else's records", "my own data"):
                yield f"can {who} {action} {obj}", 6
    for q in (
        "who has access",
        "is it safe",
        "deploy this",
        "how much does it cost",
        "what about passwords",
        "show me everything",
    ):
        yield q, 6


TEST = (
    (
        "Can visitors see my entries?",
        "Can anonymous people read this table?",
        "What can a guest view?",
        "Could a stranger see anything?",
    ),
    (
        "Can guests modify a row?",
        "Would a stranger be able to edit this?",
        "Could the public change entries?",
        "Can someone signed out update a note?",
    ),
    (
        "Will I see my own profile?",
        "Does the owner still see their records?",
        "Can I read my personal notes?",
        "Could members view their own stuff?",
    ),
    (
        "Will I be able to change my own row?",
        "Can owners still update their notes?",
        "Can I edit my profile?",
        "Could a user modify their own entry?",
    ),
    (
        "Can I see another person's note?",
        "Could a user read someone else's profile?",
        "Can members view other people's entries?",
        "Do I see other users' rows?",
    ),
    (
        "Could I edit someone else's note?",
        "Can a member update another user's profile?",
        "Can users modify other people's rows?",
        "Could I change another person's entry?",
    ),
    (
        "Can users delete their accounts?",
        "Can anyone create a record?",
        "Is my database encrypted?",
        "Is this live yet?",
    ),
)
