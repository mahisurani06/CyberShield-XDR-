import re
import ipaddress


_IP_PATTERN = re.compile(
    r"\b(?:\d{1,3}\.){3}\d{1,3}\b"
)
_URL_PATTERN = re.compile(r"https?://[^\s]+")
_EMAIL_PATTERN = re.compile(
    r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"
)
_DOMAIN_PATTERN = re.compile(
    r"\b(?:[a-zA-Z0-9-]+\.)+[a-zA-Z]{2,}\b"
)
_HASH_PATTERN = re.compile(r"\b[a-fA-F0-9]{32}\b")
_FILENAME_EXTENSIONS = {
    ".exe",
    ".bat",
    ".cmd",
    ".vbs",
    ".js",
}


def _mask_spans(text: str, spans: list[tuple[int, int]]) -> str:
    masked = list(text)

    for start, end in spans:
        masked[start:end] = " " * (end - start)

    return "".join(masked)


def extract_iocs(text: str):

    iocs = []

    protected_spans = []

    for match in _IP_PATTERN.finditer(text):
        indicator = match.group()

        try:
            ipaddress.IPv4Address(indicator)
        except ipaddress.AddressValueError:
            continue

        iocs.append(("IP", indicator))
        protected_spans.append(match.span())

    for match in _URL_PATTERN.finditer(text):
        iocs.append(("URL", match.group()))
        protected_spans.append(match.span())

    for match in _EMAIL_PATTERN.finditer(text):
        iocs.append(("Email", match.group()))
        protected_spans.append(match.span())

    domain_text = _mask_spans(text, protected_spans)

    for match in _DOMAIN_PATTERN.finditer(domain_text):
        indicator = match.group()
        extension = "." + indicator.rsplit(".", 1)[-1].lower()

        if extension in _FILENAME_EXTENSIONS:
            continue

        iocs.append(("Domain", indicator))

    for match in _HASH_PATTERN.finditer(text):
        iocs.append(("Hash", match.group()))

    return iocs

if __name__ == "__main__":
    text = "Suspicious email received from attacker@gmail.com"

    print(extract_iocs(text))