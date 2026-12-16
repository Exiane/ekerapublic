"""Le cache distant est sauvegardé et restauré par les étapes CircleCI."""
import os
import secrets
from pathlib import Path

from .budget_guard import Blocked, require, workflow


class Claim:
    def __init__(self, root=Path("/tmp"), cache=None):
        self.root, self.cache = root, cache
        self.nonce = root / "p0-nonce"
        self.copy = root / "p0-claim" / "nonce"

    def prepare(self, wid):
        workflow(wid)
        try:
            nonce = secrets.token_hex(32)
            with (self.root / "p0-workflow").open("x") as f:
                f.write(wid)
            with self.nonce.open("x") as f:
                f.write(nonce)
            self.copy.parent.mkdir()
            self.copy.write_text(nonce)
            if self.cache is not None:
                # Simulation locale : publication atomique, première écriture gagnante.
                dest = self.cache / f"p0-dryrun-claim-{wid}-fin"
                try:
                    os.link(self.copy, dest)
                except FileExistsError:
                    pass
                self.copy.unlink()
                self.copy.write_bytes(dest.read_bytes())
        except OSError:
            raise Blocked(24) from None

    def take(self, wid):
        workflow(wid)
        try:
            (self.root / "p0-lock").touch(exist_ok=False)
            require((self.root / "p0-workflow").read_text() == wid, 24)
            nonce = self.nonce.read_bytes()
            require(len(nonce) == 64 and secrets.compare_digest(nonce, self.copy.read_bytes()), 24)
        except OSError:
            raise Blocked(24) from None
