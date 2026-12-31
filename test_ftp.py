"""FTP-test met echte TCP-verbindingen, lokaal en vanuit de Docker-bridge in CI."""
from concurrent.futures import ThreadPoolExecutor
import inspect
import os
import socket
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

import humax
import preferences


LINE = b"-rw-r--r-- 1 root root 4 Jan 01 10:00 Test.ts\r\n"


def peer(listener, expected, destination):
    """Simuleer alleen LIST en RETR. Verbind uitsluitend met ons eigen testadres."""
    ports = []
    connection, _ = listener.accept()
    with connection, connection.makefile("rb") as stream:
        connection.settimeout(10)
        connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        connection.sendall(b"220 Test\r\n")
        for raw in stream:
            cmd = raw.decode("ascii").strip()
            if cmd == "QUIT":
                connection.sendall(b"221 Bye\r\n")
                break
            if cmd == "USER HumaxFTP":
                connection.sendall(b"230 OK\r\n")
                continue
            if cmd == "PWD":
                connection.sendall(b'257 "/media/My Video"\r\n')
                continue
            if cmd.startswith("PORT "):
                *ip, high, low = cmd[5:].split(",")
                port = int(high) * 256 + int(low)
                if ".".join(ip) != expected or port not in humax.DATA_PORTS:
                    raise AssertionError("Onjuist adres of poort in PORT")
                ports.append(port)
            elif cmd in ("LIST", "RETR Test.ts"):
                connection.sendall(b"150 Opening data connection\r\n")
                # Op loopback kan de kernel ook een van de vier datapoorten
                # als bronpoort kiezen. Houd die na sluiten niet bezet.
                with socket.socket() as data:
                    data.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    data.settimeout(5)
                    data.bind((destination, 0))
                    data.connect((destination, ports[-1]))
                    data.sendall(LINE if cmd == "LIST" else b"test")
                connection.sendall(b"226 Complete\r\n")
                continue
            elif cmd not in ("TYPE I", "TYPE A", "CWD My Video", "CWD /media/My Video"):
                raise AssertionError("Onverwachte opdracht")
            connection.sendall(b"200 OK\r\n")
    return ports


def exercise(host, port, active_ip, count):
    with humax.ActiveFTP(timeout=5) as ftp:
        ftp.connect(host, port)
        ftp.active_ip = active_ip
        for _ in range(count):
            files, _ = humax.listing(ftp)
            assert files["Test.ts"][0] == 4
            received = bytearray()
            ftp.retrbinary("RETR Test.ts", received.extend)
            assert received == b"test"


def run_test(host, active_ip, count, container=None):
    with socket.socket() as listener, ThreadPoolExecutor(max_workers=1) as pool:
        listener.bind((host, 0))
        listener.listen(1)
        listener.settimeout(10)
        port = listener.getsockname()[1]
        future = pool.submit(peer, listener, active_ip or host, host)
        if container:
            # De testclient gebruikt de instellingen en FTP-code uit het gebouwde image.
            code = ("import sys, library, humax\n" + inspect.getsource(exercise) +
                    "\ntarget = library.endpoint()\n"
                    "exercise(target.host, int(sys.argv[1]), target.active_ip, int(sys.argv[2]))")
            user = f"{os.getuid()}:{os.getgid()}"
            subprocess.run(["docker", "exec", "-u", user, container, "python", "-c", code, str(port), str(count)],
                           check=True, timeout=40)
        else:
            exercise(host, port, active_ip, count)
        return future.result(timeout=10)


class ActiveFTPTests(unittest.TestCase):
    def test_host_and_bridge(self):
        for address in ("", "192.168.1.20"):
            with self.subTest(address=address):
                ports = run_test("127.0.0.1", address, 50)
                self.assertEqual(len(ports), 100)
                self.assertEqual(set(ports), set(humax.DATA_PORTS))

    def test_occupied_port(self):
        with socket.socket() as occupied:
            occupied.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            occupied.bind(("127.0.0.1", 51000))
            occupied.listen(1)
            ports = run_test("127.0.0.1", "", 5)
        self.assertEqual(set(ports), {51001, 51002, 51003})

    def test_unexpected_peer(self):
        ftp = humax.ActiveFTP(timeout=2)
        ftp.sock = Mock()
        ftp.sock.getsockname.return_value = ("127.0.0.1", 1234)
        ftp.sock.getpeername.return_value = ("192.168.1.50", 21)
        with patch.object(ftp, "sendport") as port, patch.object(ftp, "sendcmd") as command:
            with socket.socket() as foreign:
                def connect(_):
                    foreign.connect(port.call_args.args)
                    return "150 Opening connection"
                command.side_effect = connect
                with self.assertRaisesRegex(humax.UnexpectedDataPeer, "Onverwachte afzender"):
                    ftp.ntransfercmd("LIST")

    def test_listener(self):
        defaults = preferences.DEFAULTS
        self.assertEqual(preferences.listener(defaults), ("127.0.0.1", 8045))
        overrides, _ = preferences.environment({"FTP_ACTIVE_IP": "192.168.1.20"})
        self.assertEqual(preferences.listener(defaults | overrides), ("0.0.0.0", 8045))
        self.assertEqual(preferences.listener(defaults | {"bind":"192.168.1.20", "port":8080}),
                         ("192.168.1.20", 8080))


if __name__ == "__main__":
    gateway, container_id = sys.argv[1:]
    ports = run_test(gateway, gateway, 8, container_id)
    assert len(ports) == 16 and set(ports) == set(humax.DATA_PORTS)
