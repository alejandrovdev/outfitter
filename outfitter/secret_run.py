"""`outfitter secret run`: Keychain items go into a command's environment, never into a file.

The values are read through the Keychain wrapper and put only in the child's environment. The
child's standard output and error come back with every value replaced by a mask, also when a
value is split across reads. Standard input is inherited by the child.
"""

import os
import re
import signal
import subprocess
import sys
import threading

from . import keychain

MASK = b"********"
VARIABLE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
CHUNK = 65536


class RunError(Exception):
    pass


class Masker:
    """Replace every value in a byte stream, holding back a tail that could start a value."""

    def __init__(self, values):
        self.values = sorted({value for value in values if value}, key=len, reverse=True)
        self.longest = len(self.values[0]) if self.values else 0
        self.carry = b""

    def _hold_from(self, data):
        """Where the longest tail that is a proper prefix of some value starts (len(data) if none)."""
        for size in range(min(len(data), self.longest - 1), 0, -1):
            tail = data[-size:]
            if any(len(value) > size and value.startswith(tail) for value in self.values):
                return len(data) - size
        return len(data)

    def _process(self, data, final):
        hold = len(data) if final else self._hold_from(data)
        out, pos = [], 0
        later = {value: data.find(value) for value in self.values}  # next index of each value, from pos on
        while True:
            best = None
            for value in self.values:  # longest first, so a tie at one index keeps the longest
                index = later[value]
                if index != -1 and index < pos:
                    index = later[value] = data.find(value, pos)
                if index != -1 and (best is None or index < best[0]):
                    best = (index, len(value))
            if best is None or best[0] >= hold:
                break
            out.append(data[pos : best[0]])
            out.append(MASK)
            pos = best[0] + best[1]
            if hold < pos:  # the match swallowed the tail that was held: look at what follows it
                hold = pos if final else pos + self._hold_from(data[pos:])
        out.append(data[pos:hold])
        self.carry = data[hold:]
        return b"".join(out)

    def feed(self, chunk):
        if not self.values:
            return chunk
        return self._process(self.carry + chunk, final=False)

    def finish(self):
        if not self.values:
            return b""
        return self._process(self.carry, final=True)


def parse_bindings(specs):
    """`NAME=<service>/<account>` to [(name, service, account)]; RunError names the variable and item."""
    bindings = []
    for spec in specs:
        name, equals, item = spec.partition("=")
        if not equals or not VARIABLE.fullmatch(name):
            raise RunError(f"--env must look like NAME=<service>/<account> with a valid variable name: {spec}")
        service, slash, account = item.partition("/")
        if not slash:
            raise RunError(f"{name}: the item must look like <service>/<account>: {item}")
        try:
            keychain.validate_name(service, "the service")
            keychain.validate_name(account, "the account")
        except keychain.KeychainError as error:
            raise RunError(f"{name}: bad Keychain item {item}: {error}") from None
        if any(name == other[0] for other in bindings):
            raise RunError(f"{name} is named twice")
        bindings.append((name, service, account))
    return bindings


def parse_items(items):
    """`<service>/<account>` to [(service, account)]; RunError names the malformed item."""
    parsed = []
    for item in items:
        service, slash, account = item.partition("/")
        if not slash:
            raise RunError(f"the item must look like <service>/<account>: {item}")
        try:
            keychain.validate_name(service, "the service")
            keychain.validate_name(account, "the account")
        except keychain.KeychainError as error:
            raise RunError(f"bad Keychain item {item}: {error}") from None
        parsed.append((service, account))
    return parsed


def check(items, emit_error):
    """Exit 0 when every item exists, 1 naming the missing ones, 2 for a malformed item. No value is read."""
    try:
        parsed = parse_items(items)
    except RunError as error:
        emit_error(f"outfitter: {error}")
        return 2
    try:
        missing = [f"{s}/{a}" for s, a in parsed if not keychain.exists(s, a)]
    except keychain.KeychainError as error:
        emit_error(f"outfitter: {error}")
        return 1
    for item in missing:
        emit_error(f"outfitter: missing from the Keychain: {item}")
    return 1 if missing else 0


def _pump(stream, sink, masker):
    """Copy a child's stream to the sink, masked. When the sink is gone (its reader closed), stop
    reading and close our end, so the child's next write fails the way it would in a shell pipeline."""
    source = stream.fileno()
    try:
        while True:
            chunk = os.read(source, CHUNK)
            if not chunk:
                break
            data = masker.feed(chunk)
            if data:
                sink.write(data)
                sink.flush()
        data = masker.finish()
        if data:
            sink.write(data)
            sink.flush()
    except (OSError, ValueError):
        pass
    finally:
        stream.close()


def run(specs, command, *, emit_error=print):
    try:
        bindings = parse_bindings(specs)
    except RunError as error:
        emit_error(str(error))
        return 1
    values = {}
    for name, service, account in bindings:
        value = keychain.read(service, account)
        if value is None:
            emit_error(f"{name}: no Keychain item for {service}/{account}")
            return 1
        if "\0" in value:
            emit_error(f"{name}: the value of {service}/{account} holds a NUL byte, which an environment cannot carry")
            return 1
        values[name] = value
    environment = {**os.environ, **values}
    running = []

    def forward(number, frame):
        if running:
            try:
                running[0].send_signal(number)
            except OSError:
                pass

    forwarded = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
    before = {number: signal.signal(number, forward) for number in forwarded}
    try:
        try:
            child = subprocess.Popen(command, env=environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
        except OSError as error:
            reason = "not found" if isinstance(error, FileNotFoundError) else error.strerror or error.__class__.__name__
            emit_error(f"outfitter: cannot start {command[0]}: {reason}")
            return 127
        running.append(child)
        encoded = [value.encode("utf-8") for value in values.values()]
        pumps = [
            threading.Thread(target=_pump, args=(stream, sink, Masker(encoded)))
            for stream, sink in ((child.stdout, sys.stdout.buffer), (child.stderr, sys.stderr.buffer))
        ]
        for thread in pumps:
            thread.start()
        code = child.wait()
        for thread in pumps:
            thread.join()
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)
    return 128 - code if code < 0 else code
