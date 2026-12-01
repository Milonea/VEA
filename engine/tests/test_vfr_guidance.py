from __future__ import annotations

import re
import shlex
from pathlib import Path

from vea.cli import _cfr_proxy_file_name, _vfr_guidance_message, build_parser
from vea.models import FrameRate


def test_vfr_guidance_commands_parse_with_real_parser():
    message = _vfr_guidance_message(Path("/media/clip.mp4"))
    commands = re.findall(r"`(vea [^`]+)`", message)

    assert len(commands) >= 2
    parser = build_parser()
    subcommands = []
    for command in commands:
        argv = shlex.split(command)[1:]
        args = parser.parse_args(argv)
        assert callable(args.handler)
        subcommands.append(argv[0])
    assert "cfr-proxy" in subcommands
    assert "prepare" in subcommands
    assert "--output" not in message


def test_vfr_guidance_names_the_proxy_file_cfr_proxy_creates():
    source = Path("/media/clip.mp4")
    message = _vfr_guidance_message(source)

    assert f"PROJECT/01_SOURCE/{_cfr_proxy_file_name(source)}" in message
    assert _cfr_proxy_file_name(source) == "clip_cfr_source-fps.mp4"
    assert _cfr_proxy_file_name(source, FrameRate.parse("30000/1001")) == "clip_cfr_30000-1001.mp4"
