"""Keep temporary Git repositories independent of the caller's checkout and config."""

from __future__ import annotations

import os
import unittest
from unittest.mock import patch


class GitTestCase(unittest.TestCase):
    def setUp(self) -> None:
        super().setUp()
        environment = patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        for name in list(os.environ):
            if name.startswith("GIT_"):
                del os.environ[name]
        os.environ.update({
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0",
        })
