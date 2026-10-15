import unittest

from job_radar import candidate_key, category_for, filter_experience, normal_url, posted_day


class QualificationTests(unittest.TestCase):
    def test_zero_years_are_eligible(self):
        eligible, _, score = filter_experience("KLA", "Customer Support Engineer", "Minimum Qualifications: Bachelor's Level Degree and 0 years related work experience")
        self.assertTrue(eligible)
        self.assertGreaterEqual(score, 90)

    def test_required_prior_kla_experience_rejected(self):
        eligible, _, _ = filter_experience("KLA", "Product Install Engineer", "Previous experience on KLA equipment required. BS NCG ~ 6Y")
        self.assertFalse(eligible)

    def test_three_year_minimum_rejected(self):
        eligible, _, _ = filter_experience("KLA", "Customer Support Engineer", "Minimum Qualifications: Bachelor's Level Degree and 3 years related work experience")
        self.assertFalse(eligible)

    def test_preferred_is_not_required(self):
        eligible, _, _ = filter_experience("KLA", "Field Service Engineer", "Bachelor's degree in EE. 1-3 years experience preferred")
        self.assertTrue(eligible)

    def test_talent_pool_rejected(self):
        eligible, _, _ = filter_experience("KLA", "Customer Support Engineer 인재DB등록", "Bachelor's Level Degree and 0 years related work experience")
        self.assertFalse(eligible)

    def test_unverified_junior_status_rejected(self):
        eligible, _, _ = filter_experience("KLA", "Customer Support Engineer", "Bachelor's degree. Must know English. Excellent communications")
        self.assertFalse(eligible)


class DataTests(unittest.TestCase):
    def test_field_application_is_fae_not_fse(self):
        self.assertEqual(category_for("Field Application Engineer"), "반도체 FAE")
        self.assertEqual(category_for("Product Installation Engineer"), "반도체 FSE")

    def test_candidate_key_by_req_id(self):
        a = {"company": "KLA", "url": "https://kla.wd1.myworkdayjobs.com/en-US/Search/job/Foo_2639085"}
        b = {"company": "KLA", "url": "https://kla.wd1.myworkdayjobs.com/en-US/Search/job/Hwaseong-Korea/Foo_2639085"}
        self.assertEqual(candidate_key(a), candidate_key(b))

    def test_normal_url_discards_query_tracking(self):
        self.assertEqual(normal_url("HTTPS://EXAMPLE.COM/jobs/123/?utm_a=1"), "https://example.com/jobs/123")

    def test_only_explicit_posted_date(self):
        self.assertIsNone(posted_day("Posted 30+ Days Ago"))
        self.assertEqual(posted_day("2026-10-15T12:30:00+09:00"), "2026-10-15")


if __name__ == "__main__":
    unittest.main()
