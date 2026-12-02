import 'dart:convert';
import 'package:flutter/foundation.dart' show ValueNotifier, compute;
import 'package:shared_preferences/shared_preferences.dart' as prefs;
import 'catalog_source.dart';
import 'source_domain_config.dart';

/// One entry from the crawler's own film/series catalog.
class CatalogEntry {
  final String title;
  final int year;
  final String url;
  final String type;
  final String posterUrl, synopsis, activeSourceUrl;
  final double? rating;
  final int? tmdbId;
  final String tmdbPosterPath;
  final String originalLanguage;
  final List<String> genres;
  final List<int> genreIds;

  const CatalogEntry({
    required this.title,
    required this.year,
    required this.url,
    required this.type,
    this.posterUrl = '',
    this.synopsis = '',
    this.activeSourceUrl = '',
    this.rating,
    this.tmdbId,
    this.tmdbPosterPath = '',
    this.originalLanguage = '',
    this.genres = const [],
    this.genreIds = const [],
  });

  factory CatalogEntry.fromJson(Map<String, dynamic> json) {
    final yearValue = json['year'];
    final originalYear = yearValue is num
        ? yearValue.toInt()
        : int.tryParse(yearValue?.toString() ?? '') ?? 0;
    final url = (json['url'] ?? '').toString();
    final path = Uri.tryParse(url)?.path ?? '';
    // Prefer the trailing release year: titles such as "2099" can be misleading.
    final slugYear = RegExp(r'-(19|20)[0-9]{2}/?$').firstMatch(path);
    final releaseYear = json['type'] == 'series' && slugYear != null
        ? int.tryParse(slugYear.group(0)!.replaceAll(RegExp(r'[^0-9]'), '')) ?? originalYear
        : originalYear;
    return CatalogEntry(
      title: (json['title'] ?? '').toString(),
      year: releaseYear,
      url: url,
      type: (json['type'] ?? '') == 'series' ? 'tv' : 'movie',
      posterUrl: (json['poster_url'] ?? '').toString(),
      synopsis: (json['synopsis'] ?? '').toString(),
      activeSourceUrl: (json['active_source_url'] ?? '').toString(),
      rating: json['rating'] is num ? (json['rating'] as num).toDouble() : null,
      tmdbId: json['tmdb_id'] is int && json['tmdb_id'] > 0 ? json['tmdb_id'] as int : null,
      tmdbPosterPath: (json['tmdb_poster_path'] ?? '').toString(),
      originalLanguage: (json['original_language'] ?? '').toString(),
      genres: (json['genres'] is List)
          ? (json['genres'] as List)
              .whereType<String>().where((name) => name.trim().isNotEmpty)
              .toList(growable: false)
          : const [],
      genreIds: (json['genre_ids'] is List)
          ? (json['genre_ids'] as List).whereType<int>()
              .where((id) => id > 0).toList(growable: false)
          : const [],
    );
  }
}

/// One poster policy for Home, Film, Series, Filter and Search:
/// prefer verified TMDB artwork, then the original catalog fallback.
String preferredCatalogPoster(CatalogEntry entry, {String tmdbPoster = ''}) {
  final remote = tmdbPoster.trim();
  if (remote.startsWith('/') ||
      remote.startsWith('https://image.tmdb.org/t/p/')) {
    return remote;
  }
  final stored = entry.tmdbPosterPath.trim();
  if (stored.startsWith('/') ||
      stored.startsWith('https://image.tmdb.org/t/p/')) {
    return stored;
  }
  return entry.posterUrl.startsWith('https://') ? entry.posterUrl : '';
}

class FilmStreamCatalog {
  FilmStreamCatalog._();
  static Future<List<CatalogEntry>>? _cached;
  static Future<List<CatalogEntry>>? _baseCached;

  /// True while no base catalog could be loaded or downloaded (first launch
  /// without internet). The UI shows a retry banner; nothing is cached then.
  static final ValueNotifier<bool> baseUnavailable = ValueNotifier(false);

  /// Base catalog + titles found by the on-device scanner.
  static Future<List<CatalogEntry>> load() => _cached ??= _loadMerged();

  /// The hosted base catalog only (no on-device additions). The APK does not
  /// contain it: it comes from the on-device cache, or is downloaded on the
  /// first launch.
  static Future<List<CatalogEntry>> baseCatalog() =>
      _baseCached ??= _loadBase();

  /// Old name, kept so existing callers keep compiling.
  static Future<List<CatalogEntry>> bundledOnly() => baseCatalog();

  static Future<List<CatalogEntry>> _loadBase() async {
    final cached = await CatalogSource.readCached();
    if (cached != null) {
      try {
        final entries = await compute(_parseCatalog, cached);
        if (entries.isNotEmpty) {
          baseUnavailable.value = false;
          return entries;
        }
      } catch (_) {}
      await CatalogSource.discardCache(); // damaged: download again below
    }
    // First launch (or damaged cache): the catalog has to be downloaded.
    final fetched = await CatalogSource.fetch(force: true, haveCache: false);
    if (fetched != null) {
      try {
        final entries = await compute(_parseCatalog, fetched.raw);
        if (entries.isNotEmpty) {
          await CatalogSource.commit(fetched);
          baseUnavailable.value = false;
          return entries;
        }
      } catch (_) {}
    }
    baseUnavailable.value = true;
    _baseCached = null; // do not remember the failure: retry on next call
    return const [];
  }

  static void refresh() { _cached = null; }

  /// Checks the hosted catalog for a newer version (conditional request, at
  /// most once per 6 hours unless [force]) and applies it when valid.
  /// Returns > 0 when the catalog changed or became available, so callers know
  /// to rebuild their indexes; 0 when nothing changed or the device is offline.
  static Future<int> syncReviewedCatalog({bool force = false}) async {
    final wasUnavailable = baseUnavailable.value;
    final before = await baseCatalog();
    if (wasUnavailable) {
      // This call just retried the first download.
      if (before.isEmpty) return 0;
      refresh();
      return before.length;
    }
    try {
      final fetched = await CatalogSource.fetch(force: force);
      if (fetched == null) return 0;
      final entries = await compute(_parseCatalog, fetched.raw);
      // Never replace a working catalog with an empty or sharply smaller one
      // (for example a broken deploy).
      if (entries.isEmpty || entries.length < before.length * 0.5) return 0;
      await CatalogSource.commit(fetched);
      _baseCached = Future.value(entries);
      refresh();
      final grown = entries.length - before.length;
      return grown > 0 ? grown : 1;
    } catch (_) {
      // Offline or invalid response: keep the catalog that already works.
      return 0;
    }
  }

  static String _normalUrl(String url) =>
      url.endsWith('/') ? url.substring(0, url.length - 1) : url;

  static Future<List<CatalogEntry>> _loadMerged() async {
    final bundled = await baseCatalog();
    // Not available yet: do not cache this result, the next call retries.
    if (baseUnavailable.value) _cached = null;
    final storage = await prefs.SharedPreferences.getInstance();
    final extraRaw = storage.getString('filmstream_local_catalog_v1') ?? '[]';
    List<dynamic> extra;
    try {
      extra = jsonDecode(extraRaw) as List<dynamic>;
    } catch (_) {
      extra = [];
    }
    final seenUrls = bundled.map((e) => '${e.type}:${_normalUrl(e.url)}').toSet();
    final seenTitles = bundled.map((e) =>
        '${e.type}:${e.year}:${e.title.toLowerCase().trim()}').toSet();
    final merged = List<CatalogEntry>.of(bundled);
    for (final item in extra.whereType<Map>()) {
      try {
        final entry = CatalogEntry.fromJson(Map<String, dynamic>.from(item));
        if (entry.title.trim().isEmpty || entry.year < 1900 ||
            entry.year > DateTime.now().year + 2) continue;
        final uri = Uri.tryParse(entry.url);
        if (uri == null || uri.scheme != 'https' || uri.userInfo.isNotEmpty ||
            uri.hasPort || !SourceDomainConfig.isKnownSourceHost(uri.host)) {
          continue;
        }
        final urlKey = '${entry.type}:${_normalUrl(entry.url)}';
        final titleKey = '${entry.type}:${entry.year}:${entry.title.toLowerCase().trim()}';
        if (seenUrls.contains(urlKey) || seenTitles.contains(titleKey)) continue;
        seenUrls.add(urlKey);
        seenTitles.add(titleKey);
        merged.add(entry);
      } catch (_) {
        // Invalid local entries must not affect the bundled catalog.
      }
    }
    return List<CatalogEntry>.unmodifiable(merged);
  }

  static Future<List<CatalogEntry>> find(String query, {String? type, int limit = 100}) async {
    final entries = await load();
    final term = query.toLowerCase().trim();
    if (term.isEmpty) return const [];
    return entries.where((entry) =>
      (type == null || entry.type == type) &&
      entry.title.toLowerCase().contains(term)).take(limit).toList(growable: false);
  }
}

// Top-level function required by compute(). It runs outside the UI isolate.
List<CatalogEntry> _parseCatalog(String raw) {
  final decoded = jsonDecode(raw) as Map<String, dynamic>;
  final items = decoded['items'] as List<dynamic>? ?? const [];
  return List<CatalogEntry>.unmodifiable(
    items.whereType<Map<String, dynamic>>().map(CatalogEntry.fromJson).where(
      (entry) => entry.title.trim().isNotEmpty &&
          entry.url.startsWith('https://') &&
          (entry.type == 'movie' || entry.type == 'tv'),
    ),
  );
}
