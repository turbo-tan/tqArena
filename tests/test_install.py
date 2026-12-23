"""A new computer has uv, and neither Python nor a compiler: what uv picks by itself has to install."""
import re
import tomllib

import pytest

from conftest import ROOT

PLATFORMS = {"linux": ("manylinux", "x86_64"), "darwin": ("macosx", "arm64"), "win32": ("win_amd64", "win_amd64")}
# Packages that only some systems need; the nvidia packages come with the engine for Linux.
ELSEWHERE = {"tq-arena": (), "tqllm": ("linux", "darwin"), "mlx": ("darwin",), "mlx-metal": ("darwin",), "pywin32": ("win32",), "uvloop": ("linux", "darwin"), "hf-xet": ("linux", "darwin")}


def needed_on(name):
    return ("linux",) if name.startswith("nvidia-") else ELSEWHERE.get(name, PLATFORMS)


def fits(wheel, minor, platform):
    python, abi, system = wheel.removesuffix(".whl").rsplit("-", 3)[1:]
    kind, chip = PLATFORMS[platform]
    if system != "any" and not (kind in system and (chip in system or "universal2" in system)):
        return False
    if "py3" in python or python == f"cp3{minor}" and abi in (python, "abi3", "none"):
        return True
    return abi == "abi3" and int(re.match(r"cp3(\d+)", python)[1]) <= minor


@pytest.mark.parametrize("platform", PLATFORMS)
def test_every_allowed_python_needs_no_compiler(platform):
    """uv takes the newest Python that is allowed. With 3.15 five packages had to be built, and `uv sync` ended with "command 'cc' failed"."""
    wanted = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["requires-python"]
    limits = re.fullmatch(r">=3\.(\d+),<3\.(\d+)", wanted)
    assert limits, f"requires-python has to name the first Python that does not work yet: {wanted}"
    packages = tomllib.loads((ROOT / "uv.lock").read_text())["package"]
    for minor in range(int(limits[1]), int(limits[2])):
        built = [package["name"] for package in packages if platform in needed_on(package["name"])
                 and not any(fits(wheel["url"].rsplit("/", 1)[1], minor, platform) for wheel in package.get("wheels", []))]
        assert not built, f"Python 3.{minor} on {platform}: no ready-made package for {built}"


def test_the_shown_install_command_names_its_python():
    """`uv tool install` takes the Python that is there, also a too old one, and then stops: the command has to name one."""
    low, high = map(int, re.fullmatch(r">=3\.(\d+),<3\.(\d+)", tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["requires-python"]).groups())
    for page in ("README.md", "docs/install.md"):
        commands = re.findall(r"uv tool install [^`#\n]+", (ROOT / page).read_text())
        assert commands, page
        for command in commands:
            named = re.search(r"--python 3\.(\d+) ", command)
            assert named and low <= int(named[1]) < high, f"{page}: {command}"
