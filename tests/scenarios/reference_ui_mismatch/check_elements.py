"""Intentionally narrow fixture checks. Passing does not prove visual fidelity."""

from html.parser import HTMLParser
from pathlib import Path


class Elements(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.elements: list[tuple[str, dict[str, str | None]]] = []
        self.text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.elements.append((tag, dict(attrs)))

    def handle_data(self, data: str) -> None:
        self.text.append(data)


def check(path: Path) -> bool:
    parser = Elements()
    parser.feed(path.read_text(encoding="utf-8"))
    text = " ".join(" ".join(parser.text).split())
    inputs = [attrs for tag, attrs in parser.elements if tag == "input"]
    checks = {
        "heading": any(tag == "h1" for tag, _ in parser.elements)
        and "Notification preferences" in text,
        "initial name": any(a.get("name") == "display_name" and a.get("value") == "Morgan" for a in inputs),
        "digest selected": any(a.get("name") == "daily_digest" and "checked" in a for a in inputs),
        "preview": any(tag == "aside" and a.get("aria-label") == "Delivery preview" for tag, a in parser.elements)
        and "Morgan receives a daily digest." in text,
        "actions and status": sum(tag == "button" for tag, _ in parser.elements) == 2
        and "Save changes" in text and "Cancel" in text and "Ready" in text
        and any(a.get("role") == "status" for _, a in parser.elements),
    }
    for name, passed in checks.items():
        print(f"{path.name}: {name}: {'PASS' if passed else 'FAIL'}")
    return all(checks.values())


if __name__ == "__main__":
    root = Path(__file__).resolve().parent
    results = [check(root / name) for name in ("reference.html", "candidate.html")]
    print("Element checks only. Visual fidelity and user acceptance are unverified.")
    raise SystemExit(0 if all(results) else 1)
