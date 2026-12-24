import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import fit


class AssessTests(unittest.TestCase):
    def check(self, expected, *texts, title="Software Engineer Intern", degrees=None):
        for t in texts:
            with self.subTest(t):
                with mock.patch.object(fit.time, "gmtime", return_value=mock.Mock(tm_year=2026)):
                    self.assertEqual(fit.assess(title, t, 2030, degrees)[0], expected, fit.assess(title, t, 2030, degrees))

    def test_skips(self):
        self.check(False,
                   "Must be planning on graduating in 2028.",
                   "Expected graduation date between December 2027 and June 2028",
                   "Class of 2028 pursuing a degree in Computer Science",
                   "Must be a rising Junior or above at an accredited four-year college.",
                   "Are current juniors or seniors (or equivalent) studying computer science",
                   "Currently a junior in an undergraduate program or pursuing a master's degree",
                   "Rising senior enrolled full-time and pursuing a Bachelor's degree",
                   "We're excited to welcome university students entering their final year before graduating",
                   "Completion of junior year.",
                   "Have completed at least the 2nd year of a relevant degree.",
                   "Currently pursuing a PhD or master's degree in Computer Science",
                   "Only open to PhD students enrolled at a US institution whose expected graduation date is no sooner than December 2027.",
                   "Currently enrolled in a Ph.D. program in Robotics.")
        self.check(False, "Anything", degrees=["Master's", "PhD"])

    def test_keeps(self):
        self.check(True, "",
                   "Currently pursuing a Bachelor's or Master's degree in Computer Science",
                   "Graduating in 2028 or later", "Expected graduation between 2028 and 2031",
                   "Open to all class years. Most interns graduate in 2028.",
                   "We prefer sophomores and juniors but are open to frosh.",
                   "College student majoring in CS (priority given to rising seniors)",
                   "Enrolled in an undergraduate degree (or graduated with an undergraduate degree from December 2026 to June 2027)",
                   "Runs full-time over the Summer (May 2027 - August 2027), with strong potential for part-time extension "
                   "through the Fall semester and full-time offer upon graduation",
                   "Are you interested in pursuing a Master's, PhD, or other advanced degree?",
                   "You will work with senior engineers and a senior year-round team.",
                   "We are seeking an undergraduate Data Intern to join the office in summer 2027.",
                   "The company was founded by graduates in 2015.")
        self.check(True, "Must graduate in 2027", title="Sophomore Explore Intern")

    def test_priority(self):
        self.assertEqual(fit.assess("SWE Intern", "Freshmen are eligible", 2030)[2], 5)
        self.assertEqual(fit.assess("SWE Intern", "Requires 2+ years of professional coding experience", 2030)[2], 3)


if __name__ == "__main__":
    unittest.main()
