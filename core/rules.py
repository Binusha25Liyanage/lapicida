"""Filename rules: pattern -> settings applied automatically when files are added."""
import fnmatch


def matches(pattern, filename):
    pattern = (pattern or "").strip().lower()
    if not pattern:
        return False
    if "*" not in pattern and "?" not in pattern:
        # plain text = "name contains", ".xlsx" = extension
        if pattern.startswith("."):
            return filename.lower().endswith(pattern)
        return pattern in filename.lower()
    return fnmatch.fnmatch(filename.lower(), pattern)


def rule_overrides(rules, filename):
    """Returns (merged settings, [rule names]). Later rules win."""
    over, names = {}, []
    for r in rules or []:
        if r.get("enabled", True) and matches(r.get("pattern"), filename):
            over.update(r.get("settings", {}))
            names.append(r.get("name") or r.get("pattern"))
    return over, names


def describe(settings):
    return ", ".join(f"{k.replace('_', ' ')}={v}" for k, v in settings.items()) or "(nothing)"
