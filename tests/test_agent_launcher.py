import os
import unittest
from unittest.mock import patch

from twicc.agent_launcher import configure_agent_launcher


class AgentLauncherTests(unittest.TestCase):
    def test_default_defers_binary_resolution(self):
        def resolve_binary():
            self.fail("The default launch should resolve its own binary")

        env = {"EXISTING": "value"}
        with patch.dict(os.environ, {"TWICC_AGENT_LAUNCHER": ""}):
            self.assertIsNone(configure_agent_launcher(resolve_binary, env))
        self.assertEqual(env, {"EXISTING": "value"})

    def test_configured_launcher_receives_real_binary(self):
        env = {"EXISTING": "value"}
        with patch.dict(os.environ, {"TWICC_AGENT_LAUNCHER": "/local/agent launcher"}):
            launcher = configure_agent_launcher(lambda: "/runtime/agent binary", env)
        self.assertEqual(launcher, "/local/agent launcher")
        self.assertEqual(env, {"EXISTING": "value", "TWICC_AGENT_REAL_BINARY": "/runtime/agent binary"})
