import 'package:filmstream_personal/catalog_poster_display.dart';
import 'package:filmstream_personal/filmstream_catalog.dart';
import 'package:filmstream_personal/main.dart'
    show LocalCatalogMetadata, Movie, MovieTile;
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  test('TMDB-first waits only for catalog entries with a verified TMDB ID', () {
    expect(CatalogPosterDisplay.waitsForVerifiedTmdb(
      poster: 'https://source.example/poster.jpg', tmdbId: 1234), isTrue);
    expect(CatalogPosterDisplay.waitsForVerifiedTmdb(
      poster: 'https://source.example/poster.jpg', tmdbId: null), isFalse);
    expect(CatalogPosterDisplay.waitsForVerifiedTmdb(
      poster: 'https://source.example/poster.jpg', tmdbId: -1234), isFalse);
    expect(CatalogPosterDisplay.waitsForVerifiedTmdb(
      poster: '/abc.jpg', tmdbId: 1234), isFalse);
    expect(CatalogPosterDisplay.waitsForVerifiedTmdb(
      poster: 'https://image.tmdb.org/t/p/w500/abc.jpg', tmdbId: 1234),
      isFalse);
    expect(CatalogPosterDisplay.waitsForVerifiedTmdb(
      poster: '', tmdbId: 1234), isTrue);
  });

  testWidgets('catalog TMDB lookup shows Home-style placeholder, no LK21 flash',
      (tester) async {
    final movie=Movie.fromJson({
      'id': 1234,
      'title': 'Sample Film',
      'poster_path': 'https://source.example/film.jpg',
      'vote_average': 8.0,
      'release_date': '2026-11-01',
      'media_type': 'movie',
    });
    await tester.pumpWidget(MaterialApp(
      home: Scaffold(body: SizedBox(
        width: 220,
        height: 340,
        child: MovieTile(
          movie: movie,
          onTap: (_) {},
          showPoster: false,
        ),
      )),
    ));
    expect(find.text('Sample Film'), findsOneWidget);
    expect(find.text('Film  ·  2026'), findsOneWidget);
    // The app must not download or paint LK21 while a verified TMDB ID
    // is still being resolved. Placeholder and rating remain visible.
    expect(find.byType(Image), findsNothing);
    expect(find.byIcon(Icons.movie_outlined), findsOneWidget);
    expect(find.text('8.0'), findsOneWidget);
  });

  test('poster policy: TMDB ID -> TMDB poster, no TMDB ID -> LK21 poster', () async {
    const withoutId = CatalogEntry(title: 'Local Only', year: 2024,
      type: 'movie', url: 'https://example.org/local-only-2024',
      posterUrl: 'https://source.example/local.jpg');
    // No TMDB ID: LK21 poster immediately, never a TMDB lookup.
    expect(LocalCatalogMetadata.needsTmdbLookup(withoutId), isFalse);
    expect(await LocalCatalogMetadata.posterForEntry(withoutId),
      'https://source.example/local.jpg');

    const withIdAndPath = CatalogEntry(title: 'Known', year: 2024,
      type: 'movie', url: 'https://example.org/known-2024',
      posterUrl: 'https://source.example/known.jpg',
      tmdbId: 42, tmdbPosterPath: '/known-tmdb.jpg');
    // TMDB ID with a stored TMDB poster path: shown as is, no request.
    expect(LocalCatalogMetadata.needsTmdbLookup(withIdAndPath), isFalse);
    expect(await LocalCatalogMetadata.posterForEntry(withIdAndPath),
      '/known-tmdb.jpg');

    const withIdOnly = CatalogEntry(title: 'Known Too', year: 2024,
      type: 'tv', url: 'https://example.org/known-too-2024',
      posterUrl: 'https://source.example/known-too.jpg', tmdbId: 43);
    // TMDB ID without a poster path: waits for that ID's TMDB poster.
    expect(LocalCatalogMetadata.needsTmdbLookup(withIdOnly), isTrue);
  });
}
