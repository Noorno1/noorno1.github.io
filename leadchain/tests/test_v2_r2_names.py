"""R2: the name model, on the four bench subjects and the held-out case. Strings follow real captions and register
formats (court opinions, DOC records, news); no answer key is used."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from names import NameModel  # noqa: E402


class TestParse(unittest.TestCase):
    def test_last_comma_first(self):
        self.assertEqual(NameModel.parse("Dippolito, Dalia"), (["dalia"], [], ["dippolito"]))

    def test_titles_and_suffixes(self):
        self.assertEqual(NameModel.parse("Dr Mahaveer Mehta"), (["mahaveer"], [], ["mehta"]))
        self.assertEqual(NameModel.parse("Robert Smith Jr."), (["robert"], [], ["smith"]))

    def test_particles_and_hyphens(self):
        g, m, f = NameModel.parse("Ana van der Berg")
        self.assertEqual((g, f), (["ana"], ["van der berg"]))
        self.assertIn("jones", NameModel.parse("Mary Smith-Jones")[2])

    def test_maiden(self):
        self.assertIn("doe", NameModel.parse("Jane Smith (née Doe)")[2])


class TestBench(unittest.TestCase):
    def test_dippolito_is_a_family_name_never_a_middle(self):
        m = NameModel.build("Dalia Dippolito")
        self.assertEqual(m.families, {"dippolito"})
        self.assertFalse(m.middles)
        caption = "DALIA DIPPOLITO, Appellant, v. STATE OF FLORIDA, Appellee. No. 4D11-3567"
        self.assertTrue(m.names_in_full(caption))
        self.assertEqual(m.captions(caption)[0]["side"], "appellant")
        self.assertEqual(m.captions("Dippolito v. State, 225 So. 3d 233")[0]["side"], "appellant")
        self.assertFalse(m.middle_conflicts(caption))
        self.assertTrue(m.names_in_full("Dalia D'Ippolito was sentenced"))

    def test_watts_aliases_and_nickname(self):
        m = NameModel.build("Christopher Watts", ["Chris Watts", "Christopher Lee Watts"])
        self.assertIn("lee", m.middles)
        for s in ("Christopher Lee Watts pleaded guilty", "Chris Watts, 33, of Frederick", "WATTS, CHRISTOPHER L",
                  "#ChrisWatts trended", "The People of the State of Colorado v. Christopher Watts"):
            self.assertTrue(m.names_in_full(s), s)
        self.assertEqual(m.middle_conflicts("Christopher J. Watts of Ohio"), {"j"})
        self.assertFalse(m.middle_conflicts("Christopher L. Watts"))
        self.assertFalse(m.names_in_full("Watts pleaded guilty"))
        self.assertEqual(m.mentions("Watts pleaded guilty.")["surname_only"], 1)
        # a sentence end then the name again is two mentions, not a middle name "watts"
        self.assertFalse(m.middle_conflicts("Christopher Watts. Christopher Watts said"))

    def test_kohberger_caption(self):
        m = NameModel.build("Bryan Kohberger", ["Bryan Christopher Kohberger"])
        cap = "STATE OF IDAHO, Plaintiff, v. BRYAN C. KOHBERGER, Defendant. Case No. CR29-22-2805"
        self.assertTrue(m.names_in_full(cap))
        self.assertEqual(m.captions(cap)[0]["side"], "defendant")
        self.assertFalse(m.middle_conflicts(cap))
        self.assertEqual(m.middle_conflicts("Bryan M. Kohberger of Texas"), {"m"})

    def test_clinic_owner(self):
        m = NameModel.build("Dr Mahaveer Mehta")
        self.assertTrue(m.names_in_full("Dr. Mahaveer Mehta, Specialist Paediatrician"))
        self.assertTrue(m.names_in_full("Dr Mahavir Mehta"))

    def test_held_out_peterson(self):
        m = NameModel.build("Scott Peterson", ["Scott Lee Peterson"])
        self.assertTrue(m.names_in_full("People v. Scott Lee Peterson (2020) 10 Cal.5th 409"))
        self.assertEqual(m.captions("People v. Peterson")[0]["side"], "defendant")

    def test_surname_only_and_other_given_name(self):
        m = NameModel.build("Christopher Watts")
        self.assertFalse(m.names_in_full("Shanann Watts and her daughters"))
        self.assertFalse(m.names_in_full("Christopher Wattsford"))


if __name__ == "__main__":
    unittest.main()
