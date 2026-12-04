import socket
import unittest
from unittest import mock

from tests.test_browser import STAND_IN


class LocalServers(unittest.TestCase):
    """Binding a stand-in server must not look up its own name: on some CI runners the
    reverse lookup of 127.0.0.1 hangs for tens of seconds."""

    def test_the_threaded_stand_in_server_never_resolves_its_name(self):
        from tests.stand_ins import LocalServer

        with mock.patch.object(socket, "getfqdn", side_effect=AssertionError("getfqdn called")):
            server = LocalServer(("127.0.0.1", 0), object)
        self.addCleanup(server.server_close)
        self.assertEqual(server.server_name, "127.0.0.1")

    def test_the_stand_in_browser_does_not_use_the_resolving_server(self):
        self.assertNotIn("http.server.HTTPServer((", STAND_IN)
        self.assertIn("socketserver.TCPServer.server_bind(self)", STAND_IN)


if __name__ == "__main__":
    unittest.main()
