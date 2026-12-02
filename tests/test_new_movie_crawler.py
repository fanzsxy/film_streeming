import unittest

from crawler.crawl_new_movies import identity, parse_listing


class NewMovieCrawlerTests(unittest.TestCase):
    def test_identity_normalizes_accents_and_punctuation(self):
        self.assertEqual(
            identity({"type": "movie", "title": "Amélie!", "year": "2001"}),
            identity({"type": "movie", "title": "Amelie", "year": 2001}),
        )

    def test_identity_keeps_year_and_type_distinct(self):
        base = {"title": "Example Film", "year": 2024, "type": "movie"}
        self.assertNotEqual(identity(base), identity({**base, "year": 2023}))
        self.assertNotEqual(identity(base), identity({**base, "type": "series"}))

    def test_parse_listing_extracts_only_dated_same_host_movies(self):
        html = """
        <article><a href="/movie/example-film-2025">
          <h3>Example Film</h3></a></article>
        <article><a href="https://other.example/movie/not-ours-2024">
          <h3>Not ours</h3></a></article>
        <article><a href="/category/action"><h3>Genre</h3></a></article>
        """
        rows = parse_listing(
            html, "https://films.example/latest", "films.example", today_year=2026
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["title"], "Example Film")
        self.assertEqual(rows[0]["year"], 2025)
        self.assertEqual(rows[0]["type"], "movie")

    def test_parse_listing_deduplicates_same_detail_url(self):
        html = """
        <article>
          <a href="/movie/example-film-2025"><h3>Example Film</h3></a>
          <a href="/movie/example-film-2025"><img alt="poster"></a>
        </article>
        """
        rows = parse_listing(
            html, "https://films.example/latest", "films.example", today_year=2026
        )
        self.assertEqual(len(rows), 1)


if __name__ == "__main__":
    unittest.main()
