import unittest

from app.services.ioc_detector import extract_iocs


class ExtractIocsTests(unittest.TestCase):
    def test_valid_ip(self):
        self.assertIn(("IP", "192.168.1.10"), extract_iocs("192.168.1.10"))

    def test_invalid_ip_is_not_detected(self):
        self.assertNotIn(("IP", "999.999.999.999"), extract_iocs("999.999.999.999"))

    def test_valid_domain(self):
        self.assertIn(("Domain", "evil.com"), extract_iocs("evil.com"))

    def test_url_is_not_duplicated_as_domain(self):
        indicators = extract_iocs("https://evil.com/path?q=1")

        self.assertIn(("URL", "https://evil.com/path?q=1"), indicators)
        self.assertNotIn(("Domain", "evil.com"), indicators)

    def test_email_is_not_duplicated_as_domain(self):
        indicators = extract_iocs("attacker@gmail.com")

        self.assertIn(("Email", "attacker@gmail.com"), indicators)
        self.assertNotIn(("Domain", "gmail.com"), indicators)

    def test_executable_filename_is_not_a_domain(self):
        self.assertNotIn(("Domain", "malware.exe"), extract_iocs("malware.exe"))

    def test_script_filename_is_not_a_domain(self):
        self.assertNotIn(("Domain", "script.bat"), extract_iocs("script.bat"))

    def test_combined_indicators(self):
        text = (
            "Visit https://evil.com from attacker@gmail.com; "
            "hash 44d88612fea8a8f36de82e1278abb02f and IP 192.168.1.10"
        )
        indicators = extract_iocs(text)

        self.assertIn(("URL", "https://evil.com"), indicators)
        self.assertIn(("Email", "attacker@gmail.com"), indicators)
        self.assertIn(
            ("Hash", "44d88612fea8a8f36de82e1278abb02f"),
            indicators,
        )
        self.assertIn(("IP", "192.168.1.10"), indicators)
        self.assertNotIn(("Domain", "evil.com"), indicators)
        self.assertNotIn(("Domain", "gmail.com"), indicators)

    def test_legitimate_domain_remains_detected(self):
        self.assertIn(("Domain", "malicious-login.com"), extract_iocs("malicious-login.com"))


if __name__ == "__main__":
    unittest.main()
