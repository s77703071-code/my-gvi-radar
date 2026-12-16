"""Fingerprint the application source displayed during deployment verification."""

from hashlib import sha256


ROOT_FILES = (
    "assets/twse_company_search.tsv", "assets/tpex_company_search.tsv", "assets/twse_etf_search.tsv",
    ".streamlit/config.toml", "app.py", "preview.py", "requirements.txt", "packages.txt", "release_sql.py",
    "local_ai_runner.py", "assets/workbench-dawn.webp", "assets/zhengxu.css", "zhengxu/chart_workspace.html",
    "ops/linux/README.md", "ops/rollout.md", "ops/verify_restore_generation.sql", "ops/prepare_restore_toc.py",
)


def release_paths(root):
    return sorted({
        *ROOT_FILES,
        *(path.relative_to(root).as_posix() for path in (root / "zhengxu").glob("*.py")),
        *(path.relative_to(root).as_posix() for path in (root / "sql").glob("*.sql")),
        *(path.relative_to(root).as_posix() for path in (root / "ops" / "linux").glob("zhengxu-*.timer")),
        *(path.relative_to(root).as_posix() for path in (root / "ops" / "linux").glob("zhengxu-*.service")),
    })


def normalized_text(content):
    return content.replace(b"\r\n", b"\n").rstrip(b"\n") + b"\n"


def source_fingerprint(root):
    digest = sha256()
    for name in release_paths(root):
        content = (root / name).read_bytes()
        if not name.endswith(".webp"):
            content = normalized_text(content)
        digest.update(name.encode("utf-8") + b"\0" + sha256(content).digest())
    return digest.hexdigest()
