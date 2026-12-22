import unittest
from unittest.mock import patch
from signature_network import SignatureNetwork, candidates

class SignatureNetworkTests(unittest.TestCase):
    @patch("signature_network.usb_device", side_effect=lambda name: name == "usb0")
    @patch("signature_network.devices", return_value=[
        ("wlan0", "wifi", "disconnected"),
        ("eth0", "ethernet", "connected"),
        ("usb0", "ethernet", "connected"),
        ("wlan1", "wifi", "unavailable")])
    def test_transport_selection(self, devices, usb):
        self.assertEqual(candidates("Wi-Fi"), ["wlan0"])
        self.assertEqual(candidates("Ethernet"), ["eth0"])
        self.assertEqual(candidates("USB"), ["usb0"])

    @patch("signature_network.address", return_value="192.168.50.1")
    @patch("signature_network.nm")
    @patch("signature_network.candidates", return_value=["wlan0"])
    def test_wifi_lifecycle(self, candidates, nm, address):
        network = SignatureNetwork("Wi-Fi", "wlan0")
        self.assertEqual(network.open(), "192.168.50.1")
        args = nm.call_args_list[0].args
        self.assertIn("ap", args)
        self.assertIn("shared", args)
        self.assertIn(network.password, args)
        network.close()
        nm.assert_called_with("connection", "delete", "uuid", network.id)
        self.assertFalse(network.created)

    @patch("signature_network.address", return_value="172.20.10.2")
    @patch("signature_network.nm")
    @patch("signature_network.candidates", return_value=["usb0"])
    def test_usb_dhcp_client(self, candidates, nm, address):
        network = SignatureNetwork("USB", "usb0")
        self.assertEqual(network.open(), "172.20.10.2")
        args = nm.call_args_list[0].args
        self.assertIn("auto", args)
        self.assertNotIn("shared", args)
        self.assertEqual(args[args.index("ipv4.never-default")+1], "yes")
        network.close()

    @patch("signature_network.address", return_value="192.168.50.1")
    @patch("signature_network.nm")
    @patch("signature_network.candidates", return_value=["eth0"])
    def test_ethernet_dhcp_host(self, candidates, nm, address):
        network = SignatureNetwork("Ethernet", "eth0")
        network.open()
        self.assertIn("shared", nm.call_args_list[0].args)
        network.close()

    @patch("signature_network.nm")
    @patch("signature_network.candidates", return_value=[])
    def test_unavailable_interface(self, candidates, nm):
        with self.assertRaises(ValueError):
            SignatureNetwork("Wi-Fi", "wlan0").open()
        nm.assert_not_called()

    @patch("signature_network.nm", side_effect=["", RuntimeError("activation"), ""])
    @patch("signature_network.candidates", return_value=["eth0"])
    def test_cleanup_after_activation_failure(self, candidates, nm):
        network = SignatureNetwork("Ethernet", "eth0")
        with self.assertRaises(RuntimeError):
            network.open()
        network.close()
        nm.assert_called_with("connection", "delete", "uuid", network.id)

    @patch("signature_network.nm")
    def test_close_without_creation(self, nm):
        SignatureNetwork("USB", "usb0").close()
        nm.assert_not_called()
