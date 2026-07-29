"""Fail-closed Linux sandbox construction for untrusted media decoders."""

import os
import platform
import shutil
from collections.abc import Callable, Sequence
from pathlib import Path

from studio.core.config import Settings


class DecoderSandboxUnavailableError(RuntimeError):
    """Raised when a required decoder sandbox cannot be constructed."""


def _runtime_links() -> list[str]:
    links: list[str] = []
    for destination in ("/bin", "/lib", "/lib64"):
        path = Path(destination)
        if path.is_symlink():
            links.extend(["--symlink", os.readlink(path), destination])
        elif path.exists():
            links.extend(["--ro-bind", destination, destination])
    return links


def command(
    args: Sequence[str],
    settings: Settings,
    *,
    system: Callable[[], str] = platform.system,
    which: Callable[[str], str | None] = shutil.which,
    temp_root: Path | None = None,
) -> list[str]:
    """Wrap decoder argv in a networkless, allow-listed Bubblewrap namespace."""
    original = [str(arg) for arg in args]
    if not original or settings.decoder_sandbox_mode == "disabled":
        return original

    if system().casefold() != "linux":
        if settings.decoder_sandbox_mode == "required":
            raise DecoderSandboxUnavailableError(
                "decoder sandboxing is required but supported only on Linux"
            )
        return original

    executable = which(settings.decoder_sandbox_path)
    if executable is None:
        if settings.decoder_sandbox_mode == "required":
            raise DecoderSandboxUnavailableError(
                f"required decoder sandbox executable is unavailable: "
                f"{settings.decoder_sandbox_path}"
            )
        return original

    data_root = settings.data_dir.resolve()
    # /tmp below is the container tmpfs and becomes a private tmpfs again inside
    # the decoder mount namespace; it is not a shared predictable temp file.
    scratch_root = temp_root.resolve() if temp_root is not None else Path("/tmp")  # nosec B108
    missing = [path for path in (data_root, scratch_root) if not path.is_dir()]
    if missing:
        if settings.decoder_sandbox_mode == "required":
            raise DecoderSandboxUnavailableError(
                "required decoder sandbox roots are unavailable: "
                + ", ".join(str(path) for path in missing)
            )
        return original

    # FFmpeg conventionally writes its final path. HLS also writes the path
    # supplied to -hls_segment_filename. Bind only those parent directories
    # read-write; other absolute argument directories are read-only. This keeps
    # one decoder from modifying the content store or unrelated jobs in /tmp.
    writable_arguments: set[str] = set()
    if original[0].casefold().endswith(("ffmpeg", "ffmpeg.exe")):
        if len(original) > 1 and Path(original[-1]).is_absolute():
            writable_arguments.add(original[-1])
        for index, argument in enumerate(original[:-1]):
            if argument == "-hls_segment_filename":
                writable_arguments.add(original[index + 1])

    directory_modes: dict[Path, str] = {}
    for argument in original[1:]:
        candidate = Path(argument)
        if not candidate.is_absolute():
            continue
        directory = candidate if candidate.is_dir() else candidate.parent
        try:
            directory.relative_to(data_root)
        except ValueError:
            try:
                directory.relative_to(scratch_root)
            except ValueError:
                continue
        mode = "--bind" if argument in writable_arguments else "--ro-bind"
        if directory_modes.get(directory) == "--bind":
            continue
        directory_modes[directory] = mode

    wrapped = [
        executable,
        "--die-with-parent",
        "--new-session",
        "--unshare-all",
        "--clearenv",
        "--setenv",
        "PATH",
        "/usr/local/bin:/usr/bin:/bin",
        "--setenv",
        "LANG",
        "C.UTF-8",
        "--setenv",
        "TMPDIR",
        # Bubblewrap mounts this path as a private decoder-only tmpfs below.
        "/tmp",  # nosec B108
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--ro-bind",
        "/usr",
        "/usr",
        *_runtime_links(),
        "--dir",
        "/etc",
        "--ro-bind-try",
        "/etc/alternatives",
        "/etc/alternatives",
        "--ro-bind-try",
        "/etc/fonts",
        "/etc/fonts",
        "--ro-bind-try",
        "/etc/ld.so.cache",
        "/etc/ld.so.cache",
        "--ro-bind-try",
        "/etc/localtime",
        "/etc/localtime",
        "--dir",
        "/var",
        "--dir",
        "/var/cache",
        "--ro-bind-try",
        "/var/cache/fontconfig",
        "/var/cache/fontconfig",
        "--tmpfs",
        # This is inside the private decoder namespace, not the host temporary directory.
        "/tmp",  # nosec B108
    ]
    for directory, mode in sorted(directory_modes.items(), key=lambda item: str(item[0])):
        wrapped.extend([mode, str(directory), str(directory)])
    wrapped.extend(["--chdir", "/tmp", "--", *original])  # nosec B108
    return wrapped
