import os
import shutil
import sys
import tarfile
import tempfile
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

from farm_ng.package.commands import (
    BuildProtosDevelop,
    BuildProtosEggInfo,
    BuildProtosInstall,
    CleanFilesCommand,
)
from pybind11.setup_helpers import ParallelCompile, Pybind11Extension, build_ext
from setuptools import setup

# This must match the version in setup.cfg.
__version__ = "2.3.2"


platform_cxx_flags = []

if sys.platform.startswith("darwin"):
    print("Running on macOS")
    platform_cxx_flags = [
        "-std=c++20",
        "-mmacosx-version-min=11.0",
        "-D_LIBCPP_DISABLE_DEPRECATION_WARNINGS=1",
        # GCC and Clang may support slightly different sets of warning options.
        # GCC will tolerate unknown ones by default, but Clang needs this.
        "-Wno-unknown-warning-option",
    ]
    os.environ["MACOSX_DEPLOYMENT_TARGET"] = "11.0"

elif sys.platform.startswith("linux"):
    print("Running on Linux")
    platform_cxx_flags = [
        "-std=gnu++17",
        "-fconcepts",
    ]
else:
    print("Running on another operating system")

PROTO_ROOT: str = "protos"
PACKAGE_ROOT: str = "py"


BuildProtosDevelop.user_options.append(("proto-root=", None, PROTO_ROOT))
BuildProtosDevelop.user_options.append(("package-root=", None, PACKAGE_ROOT))

BuildProtosInstall.user_options.append(("proto-root=", None, PROTO_ROOT))
BuildProtosInstall.user_options.append(("package-root=", None, PACKAGE_ROOT))

BuildProtosEggInfo.user_options.append(("proto-root=", None, PROTO_ROOT))
BuildProtosEggInfo.user_options.append(("package-root=", None, PACKAGE_ROOT))

CleanFilesCommand.user_options.append(("package-root=", None, PACKAGE_ROOT))


# Optional multithreaded build
ParallelCompile("CMAKE_BUILD_PARALLEL_LEVEL", default=4).install()

source_path = Path(__file__).resolve()
source_dir = source_path.parent


def _safe_extract_tar(tar: tarfile.TarFile, path: Path) -> None:
    """Extract ``tar`` into ``path`` guarding against path traversal."""

    def _is_within_directory(directory: Path, target: Path) -> bool:
        try:
            directory.resolve()
            target.resolve()
        except FileNotFoundError:
            # ``resolve`` raises if the path does not yet exist. In that case we
            # fall back to comparing the absolute paths.
            directory = directory.absolute()
            target = target.absolute()
        return str(target).startswith(str(directory))

    for member in tar.getmembers():
        member_path = path / member.name
        if not _is_within_directory(path, member_path):
            raise RuntimeError(
                "Refusing to extract third-party dependency because the archive "
                "contains files outside of the extraction directory"
            )

    tar.extractall(path)


def _ensure_dependency(name: str, url: str, destination: Path, sentinel: Path) -> None:
    """Ensure that the third-party dependency exists locally."""

    if sentinel.exists():
        return

    print(f"Fetching third-party dependency '{name}' from {url}")
    destination.parent.mkdir(parents=True, exist_ok=True)

    try:
        with tempfile.TemporaryDirectory() as tmp_dir:
            archive_path = Path(tmp_dir) / f"{name}.tar.gz"
            with urlopen(url) as response, open(archive_path, "wb") as archive_file:
                shutil.copyfileobj(response, archive_file)

            extract_root = Path(tmp_dir) / "extracted"
            extract_root.mkdir()

            with tarfile.open(archive_path, mode="r:gz") as tar:
                _safe_extract_tar(tar, extract_root)

            extracted_dirs = [p for p in extract_root.iterdir() if p.is_dir()]
            if not extracted_dirs:
                raise RuntimeError(
                    f"Unable to locate extracted directory for dependency '{name}'"
                )

            preferred = [p for p in extracted_dirs if p.name.lower().startswith(name.lower())]
            source_tree = preferred[0] if preferred else extracted_dirs[0]

            if destination.exists():
                shutil.rmtree(destination)
            shutil.copytree(source_tree, destination, dirs_exist_ok=True)
    except (HTTPError, URLError, tarfile.TarError, OSError) as exc:  # pragma: no cover - network failure path
        raise RuntimeError(  # pragma: no cover - network failure path
            f"Failed to download dependency '{name}' from {url}: {exc}"
        ) from exc


def ensure_thirdparty_sources() -> None:
    """Download vendored third-party dependencies if they are missing."""

    _ensure_dependency(
        name="fmt",
        url="https://github.com/fmtlib/fmt/archive/refs/tags/8.1.1.tar.gz",
        destination=source_dir / "cpp/thirdparty/fmt",
        sentinel=source_dir / "cpp/thirdparty/fmt/include/fmt/core.h",
    )
    _ensure_dependency(
        name="expected",
        url=(
            "https://github.com/TartanLlama/expected/"
            "archive/b74fecd4448a1a5549402d17ddc51e39faa5020c.tar.gz"
        ),
        destination=source_dir / "cpp/thirdparty/expected",
        sentinel=source_dir / "cpp/thirdparty/expected/include/tl/expected.hpp",
    )
    _ensure_dependency(
        name="eigen",
        url=(
            "https://gitlab.com/libeigen/eigen/-/archive/"
            "bc57b926a0214340c67d91501f4672a014ecf8fe/"
            "eigen-bc57b926a0214340c67d91501f4672a014ecf8fe.tar.gz"
        ),
        destination=source_dir / "cpp/thirdparty/eigen",
        sentinel=source_dir / "cpp/thirdparty/eigen/Eigen/Core",
    )


ensure_thirdparty_sources()


# The main interface is through Pybind11Extension.
# * You can add cxx_std=11/14/17, and then build_ext can be removed.
# * You can set include_pybind11=false to add the include directory yourself,
#   say from a submodule.
#
# Note:
#   Sort input source files if you glob sources to ensure bit-for-bit
#   reproducible builds (https://github.com/pybind/python_example/pull/53)


ext_modules = [
    Pybind11Extension(
        "farm_ng_core_pybind",
        [
            # farm-ng-control
            "py/pybind/farm_ng_core_pybind.cpp",
            "py/pybind/linalg_pybind.cpp",
            "py/pybind/lie_pybind.cpp",
            # fmt
            "cpp/thirdparty/fmt/src/format.cc",
            "cpp/thirdparty/fmt/src/os.cc",
            # farm-ng-core
            "cpp/farm_ng/core/logging/backtrace.cpp",
            "cpp/farm_ng/core/logging/expected.cpp",
            "cpp/farm_ng/core/logging/format.cpp",
            "cpp/farm_ng/core/logging/logger.cpp",
        ],
        define_macros=[("VERSION_INFO", __version__)],
        extra_compile_args=[
            *platform_cxx_flags,
            "-Wall",
            "-Wextra",
            "-Werror",
            "-Wno-unused-parameter",
            "-Wno-missing-field-initializers",
            "-Wno-unused-but-set-variable",
            "-Wno-unused-variable",
            "-Wno-unused-function",
            "-Wno-maybe-uninitialized",
            # Treat thirdparty libraries as system header directories to
            # suppress warnings from them.
            # This might allow removing some of the -Wno-* flags above.
            "-isystem",
            str(source_dir / "cpp/thirdparty/expected/include"),
            "-isystem",
            str(source_dir / "cpp/thirdparty/farm_pp/include"),
            "-isystem",
            str(source_dir / "cpp/thirdparty/fmt/include"),
            "-isystem",
            str(source_dir / "cpp/thirdparty/eigen"),
        ],
        include_dirs=[
            source_dir / "cpp",
        ],
    ),
]

setup(
    ext_modules=ext_modules,
    cmdclass={
        "install": BuildProtosInstall,
        "develop": BuildProtosDevelop,
        "egg_info": BuildProtosEggInfo,
        "clean": CleanFilesCommand,
        "build_ext": build_ext,
    },
)
