# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Standalone regression tests for the guarded Odoo launcher."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from types import SimpleNamespace

LAUNCHER = Path(__file__).with_name("odoo_secure.py")
ODOO_ROOT_VARIABLE = "LIWAN_ODOO_ROOT"
ODOO_ROOT = Path(os.environ.get(ODOO_ROOT_VARIABLE, ""))


def run_launcher(*arguments: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(LAUNCHER), *arguments],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )


# probe(incoming_id) runs convert_to_pdfa() over a one-page PDF, with or without its own /ID, and reports the /ID written.
PDFA_PROBE = """
import hashlib
import io
import json

from odoo.tools import pdf


def probe(incoming_id):
    source_writer = pdf.PdfWriter()
    page = source_writer.add_blank_page(width=200, height=200)
    page[pdf.NameObject("/Resources")] = pdf.DictionaryObject({pdf.NameObject("/Font"): pdf.DictionaryObject()})
    if incoming_id:
        source_writer.generate_file_identifiers()
    source = io.BytesIO()
    source_writer.write(source)

    writer = pdf.OdooPdfFileWriter()
    writer.cloneReaderDocumentRoot(pdf.OdooPdfFileReader(source, strict=False))
    writer._root_object[pdf.NameObject("/Outlines")] = writer._add_object(pdf.DictionaryObject())
    writer.convert_to_pdfa()
    output = io.BytesIO()
    writer.write(output)
    written = pdf.PdfReader(output).trailer.get("/ID")
    return {
        "source_has_id": "/ID" in pdf.PdfReader(source).trailer,
        "id": written and [part.original_bytes.hex() for part in written],
        "md5": hashlib.md5(source.getvalue()).hexdigest(),
    }
"""


def write_probe_root(root: Path, cli_source: str) -> None:
    """Make ``root`` an Odoo root that is the real ``odoo`` package with ``cli_source`` as its ``odoo.cli``."""
    cli = root / "odoo" / "cli"
    cli.mkdir(parents=True)
    (root / "odoo" / "__init__.py").write_text(f"__path__.append({str(ODOO_ROOT / 'odoo')!r})\n", encoding="utf-8")
    (cli / "__init__.py").write_text(cli_source, encoding="utf-8")


def load_launcher() -> object:
    spec = importlib.util.spec_from_file_location("odoo_secure", LAUNCHER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class OdooSecureLauncherTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        # CI runs this in the odoo stage (deploy/ci/odoo.sh) with ODOO_ROOT and its virtualenv, where pypdf is installed.
        if not os.environ.get(ODOO_ROOT_VARIABLE):
            message = f"{ODOO_ROOT_VARIABLE} must name an Odoo source checkout and the test must run in the Odoo virtualenv"
            raise RuntimeError(message)
        if not (ODOO_ROOT / "odoo").is_dir():
            message = f"{ODOO_ROOT_VARIABLE}={ODOO_ROOT} is not an Odoo source checkout"
            raise RuntimeError(message)

    def test_odoo_root_is_required_and_must_be_absolute_existing_directory(self) -> None:
        missing = run_launcher()
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("--odoo-root", missing.stderr)

        relative = run_launcher("--odoo-root", "relative/odoo")
        self.assertNotEqual(relative.returncode, 0)
        self.assertRegex(relative.stderr.lower(), r"absolute")

        with tempfile.TemporaryDirectory() as temp_dir:
            nonexistent = Path(temp_dir) / "does-not-exist"
            result = run_launcher("--odoo-root", str(nonexistent))
        self.assertNotEqual(result.returncode, 0)
        self.assertRegex(result.stderr.lower(), r"exist|directory")

    def test_rejects_odoo_pdf_adapter_that_selects_pypdf2(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            tools = root / "odoo" / "tools"
            cli = root / "odoo" / "cli"
            tools.mkdir(parents=True)
            cli.mkdir(parents=True)
            (root / "odoo" / "__init__.py").write_text(
                textwrap.dedent(
                    f"""
                    from pathlib import Path
                    __path__.append({str(ODOO_ROOT / 'odoo')!r})
                    """,
                ),
                encoding="utf-8",
            )
            (tools / "__init__.py").write_text(
                textwrap.dedent(
                    f"""
                    __path__.append({str(ODOO_ROOT / 'odoo' / 'tools')!r})
                    """,
                ),
                encoding="utf-8",
            )
            (tools / "pdf.py").write_text(
                "class _PyPDF2Adapter:\n    __name__ = 'PyPDF2'\n\npypdf = _PyPDF2Adapter()\n",
                encoding="utf-8",
            )
            (cli / "__init__.py").write_text("def main():\n    raise AssertionError('must fail before CLI')\n", encoding="utf-8")

            result = run_launcher("--odoo-root", str(root), "--probe")

        self.assertNotEqual(result.returncode, 0)
        self.assertRegex(result.stderr, r"PyPDF2|pypdf2")

    def test_restores_pypdf_bounded_decompressor_after_real_odoo_import(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            write_probe_root(
                root,
                textwrap.dedent(
                    """
                    import json
                    import sys
                    import zlib

                    import odoo
                    import odoo.init
                    import pypdf
                    import pypdf.filters
                    from pypdf.errors import LimitReachedError
                    from odoo.service import server

                    def main():
                        before = pypdf.filters.decompress.__module__
                        pypdf.overwrite_configuration(zlib_maximum_output_length=32)
                        try:
                            pypdf.filters.decompress(zlib.compress(b"x" * 128))
                        except LimitReachedError:
                            bounded = True
                        else:
                            bounded = False
                        print(json.dumps({
                            "argv": sys.argv[1:],
                            "evented": odoo.evented,
                            "decompress_module": before,
                            "bounded": bounded,
                            "reexec_argv": server.stripped_sys_argv(),
                        }))
                    """,
                ),
            )

            result = run_launcher("--odoo-root", str(root), "gevent", "--probe", "value")

        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["argv"], ["--probe", "value"])
        self.assertTrue(report["evented"])
        self.assertEqual(report["decompress_module"], "pypdf.filters")
        self.assertTrue(report["bounded"])
        self.assertEqual(
            report["reexec_argv"][1:],
            [f"--odoo-root={root.resolve()}", "--probe", "value"],
        )

    def test_pdfa_output_through_the_launcher_has_the_new_trailer_id(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            write_probe_root(root, f"{PDFA_PROBE}\ndef main():\n    print(json.dumps([probe(False), probe(True)]))\n")

            result = run_launcher("--odoo-root", str(root))

        self.assertEqual(result.returncode, 0, result.stderr)
        for report, incoming_id in zip(json.loads(result.stdout), (False, True), strict=True):
            self.assertEqual(report["source_has_id"], incoming_id)
            # Odoo's convert_to_pdfa() asks for the MD5 of the source twice; it replaces an incoming /ID.
            self.assertEqual(report["id"], [report["md5"]] * 2)

    def test_stock_odoo_still_writes_no_trailer_id(self) -> None:
        script = f"import sys\nsys.path.insert(0, sys.argv[1])\n{PDFA_PROBE}\nprint(json.dumps(probe(False)))\n"

        result = subprocess.run(
            [sys.executable, "-c", script, str(ODOO_ROOT)], capture_output=True, text=True, check=False,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIsNone(
            json.loads(result.stdout)["id"],
            "Odoo now writes /ID itself: delete the /ID shim in odoo_secure.py and this test "
            "(test_stock_odoo_still_writes_no_trailer_id), and delete or adjust "
            "test_clone_of_a_pdf_with_a_text_string_id_can_be_encrypted",
        )

    def test_clone_of_a_pdf_with_a_text_string_id_can_be_encrypted(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            write_probe_root(
                root,
                textwrap.dedent(
                    """
                    import io

                    from odoo.tools import pdf
                    from odoo.tools.misc import file_open

                    def main():
                        writer = pdf.OdooPdfFileWriter()
                        with file_open("base/tests/minimal.pdf", "rb") as source:
                            writer.cloneReaderDocumentRoot(pdf.OdooPdfFileReader(source, strict=False))
                            writer.encrypt("", "owner")

                        # A source /ID that holds no strings is not carried over and does not raise.
                        source_writer = pdf.PdfWriter()
                        source_writer.add_blank_page(width=200, height=200)
                        source_writer._file_identifiers = pdf.ArrayObject([pdf.generic.NullObject()] * 2)
                        source = io.BytesIO()
                        source_writer.write(source)
                        clone = pdf.OdooPdfFileWriter()
                        clone.cloneReaderDocumentRoot(pdf.OdooPdfFileReader(source, strict=False))
                        output = io.BytesIO()
                        clone.write(output)
                        assert "/ID" in pdf.PdfReader(source).trailer
                        assert "/ID" not in pdf.PdfReader(output).trailer
                    """,
                ),
            )

            result = run_launcher("--odoo-root", str(root))

        self.assertEqual(result.returncode, 0, result.stderr)

    def test_refuses_to_start_when_the_trailer_id_shim_no_longer_fits(self) -> None:
        launcher = load_launcher()

        class NoSetId:
            pass

        class OtherSignature:
            def _set_id(self, pdf_id: list, strict: bool) -> None:
                pass

        class StockShape:
            def _set_id(self, pdf_id: list) -> None:
                pass

        class CurrentPypdfWriter:
            _file_identifiers = None

        for odoo_writer, pypdf_writer, message in (
            (NoSetId, CurrentPypdfWriter, "_set_id is gone"),
            (OtherSignature, CurrentPypdfWriter, "is not \\(self, pdf_id\\)"),
            (StockShape, object, "no _file_identifiers"),
        ):
            pdf_module = SimpleNamespace(OdooPdfFileWriter=odoo_writer, PdfWriter=pypdf_writer)
            with self.subTest(message), self.assertRaisesRegex(launcher.LauncherError, message):
                launcher._wrap_pdf_set_id(pdf_module)


if __name__ == "__main__":
    unittest.main()
