import 'dart:convert';
import 'dart:io';

import 'package:http/http.dart' as http;
import 'package:path_provider/path_provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// Where the base catalog is hosted. Set your own hosting at build time:
///   flutter build apk --dart-define=CATALOG_URL=https://example.com/filmstream_catalog.json
/// The default keeps working until you have your own hosting.
const _configuredCatalogUrl = String.fromEnvironment('CATALOG_URL');
const _defaultCatalogUrl =
    'https://raw.githubusercontent.com/fanzsxy/film_streeming/main/assets/catalog/filmstream_catalog.json';
// An empty define (unset GitHub variable) must fall back to the default.
String get catalogUrl =>
    _configuredCatalogUrl.trim().isEmpty ? _defaultCatalogUrl : _configuredCatalogUrl.trim();

/// A freshly downloaded catalog that has not been validated or saved yet.
class CatalogFetch {
  final String raw;
  final String? etag, lastModified;
  const CatalogFetch(this.raw, {this.etag, this.lastModified});
}

/// The catalog is no longer bundled in the APK. It is downloaded once, kept in
/// the app's private storage, and refreshed with conditional requests
/// (ETag / Last-Modified), so an unchanged catalog costs almost nothing.
class CatalogSource {
  CatalogSource._();

  static const _fileName = 'filmstream_catalog_v1.json';
  static const _etagKey = 'filmstream_catalog_etag_v1';
  static const _modifiedKey = 'filmstream_catalog_modified_v1';
  static const _checkedKey = 'filmstream_catalog_checked_v2';
  static const maxBytes = 60 * 1000 * 1000;
  static const checkInterval = Duration(hours: 6);

  /// Tests point this at a temporary directory.
  static Directory? debugDirectory;

  static Uri? get _uri {
    final uri = Uri.tryParse(catalogUrl);
    if (uri == null || uri.scheme != 'https' || uri.host.isEmpty ||
        uri.userInfo.isNotEmpty) return null;
    return uri;
  }

  static Future<File> _file() async {
    final dir = debugDirectory ?? await getApplicationSupportDirectory();
    return File('${dir.path}${Platform.pathSeparator}$_fileName');
  }

  /// The last catalog that was downloaded and validated, or null.
  static Future<String?> readCached() async {
    try {
      final file = await _file();
      if (!await file.exists()) return null;
      final raw = await file.readAsString();
      return raw.isEmpty ? null : raw;
    } catch (_) {
      return null;
    }
  }

  /// Drops a damaged cache so the next load downloads it again.
  static Future<void> discardCache() async {
    try {
      final file = await _file();
      if (await file.exists()) await file.delete();
      final prefs = await SharedPreferences.getInstance();
      await prefs.remove(_etagKey);
      await prefs.remove(_modifiedKey);
      await prefs.remove(_checkedKey);
    } catch (_) {}
  }

  /// Downloads the hosted catalog. Returns null when nothing new should be
  /// applied: not due yet, unchanged (304), offline, or a bad response.
  /// [haveCache] false forces a full download (first launch).
  static Future<CatalogFetch?> fetch({
    bool force = false,
    bool haveCache = true,
    http.Client? client,
  }) async {
    final uri = _uri;
    if (uri == null) return null;
    final prefs = await SharedPreferences.getInstance();
    final now = DateTime.now().millisecondsSinceEpoch;
    final last = prefs.getInt(_checkedKey) ?? 0;
    if (!force && haveCache &&
        now - last < checkInterval.inMilliseconds) return null;
    final headers = <String, String>{};
    if (haveCache) {
      final etag = prefs.getString(_etagKey);
      final modified = prefs.getString(_modifiedKey);
      if (etag != null && etag.isNotEmpty) headers['If-None-Match'] = etag;
      if (modified != null && modified.isNotEmpty) {
        headers['If-Modified-Since'] = modified;
      }
    }
    final http_ = client ?? http.Client();
    try {
      final response = await http_.get(uri, headers: headers)
          .timeout(const Duration(seconds: 90));
      if (response.statusCode == 304) {
        await prefs.setInt(_checkedKey, now);
        return null;
      }
      if (response.statusCode != 200 || response.bodyBytes.isEmpty ||
          response.bodyBytes.length > maxBytes) return null;
      return CatalogFetch(
        utf8.decode(response.bodyBytes),
        etag: response.headers['etag'],
        lastModified: response.headers['last-modified'],
      );
    } catch (_) {
      return null; // Offline: keep using the cached catalog.
    } finally {
      if (client == null) http_.close();
    }
  }

  /// Saves a downloaded catalog that already passed validation.
  /// Written to a temp file first, so an interrupted write never leaves a
  /// half-written catalog behind.
  static Future<void> commit(CatalogFetch fetched) async {
    final file = await _file();
    final temp = File('${file.path}.tmp');
    await temp.writeAsString(fetched.raw, flush: true);
    await temp.rename(file.path);
    final prefs = await SharedPreferences.getInstance();
    await prefs.setInt(_checkedKey, DateTime.now().millisecondsSinceEpoch);
    final etag = fetched.etag, modified = fetched.lastModified;
    if (etag != null) {
      await prefs.setString(_etagKey, etag);
    } else {
      await prefs.remove(_etagKey);
    }
    if (modified != null) {
      await prefs.setString(_modifiedKey, modified);
    } else {
      await prefs.remove(_modifiedKey);
    }
  }
}