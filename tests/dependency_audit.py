"""Сверка точных версий с публичной базой OSV; только метаданные пакетов."""

import json
import re
from pathlib import Path
from urllib.request import Request, urlopen

packages = [
    {"package": {"ecosystem": "PyPI", "name": name}, "version": version}
    for name, version in re.findall(
        r"^([\w-]+)==([^\s]+)", Path("requirements.lock").read_text(), re.MULTILINE
    )
]
# Версии готовых сборок и явно зафиксированных встроенных зависимостей.
for name, version in (
    ("bootstrap", "5.3.9"),
    ("@popperjs/core", "2.11.8"),
    ("htmx.org", "4.0.2"),
    ("lucide-static", "0.456.0"),
    ("tom-select", "2.7.0"),
    ("@orchidjs/sifter", "1.1.0"),
    ("@orchidjs/unicode-variants", "1.2.2"),
    ("chart.js", "4.6.3"),
    ("@kurkle/color", "0.6.6"),
):
    packages.append({"package": {"ecosystem": "npm", "name": name}, "version": version})

request = Request(
    "https://api.osv.dev/v1/querybatch",
    data=json.dumps({"queries": packages}).encode(),
    headers={"Content-Type": "application/json"},
)
with urlopen(request, timeout=30) as response:
    results = json.load(response)["results"]
if len(results) != len(packages) or any(row.get("next_page_token") for row in results):
    raise RuntimeError("Неполный ответ OSV; отсутствие уязвимостей не подтверждено.")
findings = [
    {**package, "vulnerabilities": result.get("vulns", [])}
    for package, result in zip(packages, results, strict=True)
]
print(json.dumps(findings, ensure_ascii=False, indent=2))
if any(row["vulnerabilities"] for row in findings):
    raise SystemExit(1)
