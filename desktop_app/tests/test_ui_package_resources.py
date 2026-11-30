from pathlib import Path
import tomllib


def test_setuptools_includes_web_pages_and_their_styles_and_scripts():
    project = Path(__file__).parents[1]
    metadata = tomllib.loads((project / "pyproject.toml").read_text(encoding="utf-8"))
    root = project / "user_interface"
    patterns = metadata["tool"]["setuptools"]["package-data"]["user_interface"]
    packaged = {path for pattern in patterns for path in root.glob(pattern)}
    for extension in ("html", "css", "js"):
        resources = set(root.rglob(f"*.{extension}"))
        assert resources and resources <= packaged
