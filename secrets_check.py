"""S26 secrets check: finds API keys and passwords typed straight into your code files.
It prints WHERE a secret seems to be and WHAT kind it looks like, never the secret itself.

Run it from your project folder:   uv run python secrets_check.py
Free, no internet. Your .env file is skipped on purpose: that is where keys belong.
"""
import pathlib
import re
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

PATTERNS = {
    "Gemini / Google key": re.compile(r"AIza[0-9A-Za-z_\-]{35}"),
    "Claude key": re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,}"),
    "OpenAI key": re.compile(r"sk-(?:proj-)?[A-Za-z0-9]{20,}"),
    "Slack token": re.compile(r"xox[abpors]-[A-Za-z0-9-]{10,}|xapp-[A-Za-z0-9-]{10,}"),
    "Password or token in code": re.compile(
        r"(?i)(api_?key|token|secret|passcode|password)\s*[:=]\s*[\"'][^\"'\s]{8,}[\"']"),
}
CHECK = {".py", ".js", ".ts", ".json", ".md", ".txt", ".toml", ".yaml", ".yml", ".ipynb", ".csv", ".html"}
SKIP_DIRS = {".venv", "venv", "node_modules", "__pycache__", ".git"}

root = pathlib.Path(".")
found = 0
for path in root.rglob("*"):
    if any(part in SKIP_DIRS for part in path.parts) or not path.is_file():
        continue
    if path.name.startswith(".env") or path.suffix.lower() not in CHECK:
        continue
    try:
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        continue
    for n, line in enumerate(lines, 1):
        for kind, pattern in PATTERNS.items():
            if pattern.search(line):
                found += 1
                print(f"  FOUND  {path}:{n}  looks like a {kind}")
                break                       # one report per line is enough

print()
gitignore = root / ".gitignore"
ignored = gitignore.exists() and any(l.strip() in (".env", ".env*", "*.env")
                                      for l in gitignore.read_text(encoding="utf-8").splitlines())
print("  .env is in .gitignore" if ignored else "  WARNING: .env is NOT in .gitignore: add a line that says .env")
if found:
    print(f"\n{found} possible secret(s) in code. Move each one to .env, read it with os.environ, "
          "and make a NEW key: a key that was ever in code or on GitHub counts as leaked.")
else:
    print("\nNo secrets found in your code files.")
