import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "skills", "po-guard", "scripts")
sys.path.insert(0, SCRIPTS)

import po_guard  # noqa: E402

RU = "nplurals=3; plural=(n%10==1 && n%100!=11 ? 0 : n%10>=2 && n%10<=4 && (n%100<10 || n%100>=20) ? 1 : 2);"
PL = "nplurals=3; plural=(n==1 ? 0 : n%10>=2 && n%10<=4 && (n%100<10 || n%100>=20) ? 1 : 2);"
DE = "nplurals=2; plural=(n != 1);"


def po(body, plural=DE, lang="de"):
    return ('msgid ""\nmsgstr ""\n"Language: %s\\n"\n"MIME-Version: 1.0\\n"\n"Content-Type: text/plain; charset=UTF-8\\n"\n'
            '"Content-Transfer-Encoding: 8bit\\n"\n"Plural-Forms: %s\\n"\n\n' % (lang, plural)) + body


class Case(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = os.path.realpath(self._tmp.name)

    def path(self, name):
        return os.path.join(self.dir, *name.split("/"))

    def write(self, name, content):
        p = self.path(name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        if isinstance(content, (dict, list)):
            content = json.dumps(content, ensure_ascii=False, indent=2) + "\n"
        with open(p, "wb") as f:
            f.write(content if isinstance(content, bytes) else content.encode("utf-8"))
        return p

    def read(self, name):
        with open(self.path(name), "rb") as f:
            return f.read()

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = po_guard.main([str(a) for a in argv])
        self.err = err.getvalue()
        return code, out.getvalue()

    def check(self, *argv):
        """Findings as {(code, severity)} plus the full list in self.findings."""
        self.code, out = self.run_cli("check", "--json", *argv)
        self.result = json.loads(out)
        self.findings = self.result["findings"]
        return {(f["code"], f["severity"]) for f in self.findings}

    def check_po(self, body, *argv, **kw):
        return self.check(self.write(kw.pop("name", "x.po"), po(body, **kw)), *argv)

    def check_json(self, source, target, lang="de", *argv):
        return self.check("--source", self.write("en.json", source), self.write(lang + ".json", target), *argv)
