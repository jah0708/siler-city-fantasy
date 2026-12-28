"""Synthetic records only. Rehearse a rollover and an interrupted publication."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import secure_site as store


class SeasonArchiveTests(unittest.TestCase):
    def test_history_survives_reload_and_invalid_replacement(self):
        key = 'synthetic test credential only'
        db = {'currentStandings': [{'name': 'A'}], 'seasons': {'2025': [{'rank': 1}]}}
        with tempfile.TemporaryDirectory() as tmp, patch.object(store, 'ENCRYPTED', Path(tmp) / 'data'):
            store.store_records(db, key)
            self.assertEqual(store.load_records(key), db)
            db['seasonArchives'] = {'2026': {'hub': {'rosters': {'17': ['Team A'] * 5000}}}}
            store.store_records(db, key)
            self.assertLess(store.ENCRYPTED.stat().st_size, 5000)
            self.assertEqual(store.load_records(key), db)
            old = store.ENCRYPTED.read_bytes()
            with patch.object(store, 'decrypt_records', return_value={'incomplete': True}):
                with self.assertRaisesRegex(ValueError, 'readback'):
                    store.store_records(db, key)
            self.assertEqual(old, store.ENCRYPTED.read_bytes())
            self.assertEqual(store.load_records(key), db)
