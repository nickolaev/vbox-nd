"""Check host-side build commands without Docker, firmware or network access."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class BuildHostTests(unittest.TestCase):
    def test_docker_platform_and_cache(self):
        with tempfile.TemporaryDirectory(prefix="vbox build ") as tmp:
            base = Path(tmp).resolve()
            firmware = base / "sample.ub"
            firmware.touch()
            docker = base / "docker"
            docker.write_text('#!/bin/sh\nprintf "%s\\n" "${DOCKER_DEFAULT_PLATFORM:-auto}" "$@"\n')
            docker.chmod(0o755)
            env = dict(os.environ, PATH=f"{base}:{os.environ['PATH']}")
            for name in ("DOCKER_PLATFORM", "DOCKER_DEFAULT_PLATFORM", "MAKEFLAGS", "MAKEOVERRIDES"):
                env.pop(name, None)
            for options, platform in [({}, "auto"), ({"DOCKER_DEFAULT_PLATFORM": "custom"}, "custom"),
                                      ({"DOCKER_PLATFORM": "override"}, "override")]:
                with self.subTest(platform=platform):
                    result = subprocess.check_output(
                        ["make", "-s", "setup", "debian-grow", "debian-tuner", "docker-image",
                         "docker-verify", "docker-qemu", f"DEBIAN_CACHE={base}",
                         f"OUT={base}", f"UPDATE={firmware}"],
                        cwd=ROOT, text=True, env={**env, **options})
                    args = result.splitlines()
                    self.assertNotIn("--platform", args)
                    self.assertEqual(args.count(platform), args.count("build") + args.count("run"))
                    self.assertIn(f"{base}:/cache", args)
                    self.assertIn(f"{firmware}:/input/update.ub:ro", args)
