import 'dart:io';

import 'package:filmstream_personal/catalog_source.dart';
import 'package:filmstream_personal/filmstream_catalog.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

const _sample = '{"version":1,"items":['
    '{"title":"Alpha","year":2020,"url":"https://tv12.lk21official.cc/alpha-2020","type":"movie","tmdb_id":1},'
    '{"title":"Beta","year":2021,"url":"https://tv9.nontondrama.my/beta-2021","type":"series"}]}';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory dir;

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    dir = await Directory.systemTemp.createTemp('catalog_source_test');
    CatalogSource.debugDirectory = dir;
  });
  tearDown(() async {
    CatalogSource.debugDirectory = null;
    await dir.delete(recursive: true);
  });

  test('empty CATALOG_URL define falls back to a valid https default', () {
    final uri = Uri.parse(catalogUrl);
    expect(uri.scheme, 'https');
    expect(uri.host, isNotEmpty);
  });

  test('first launch downloads, validates and caches the catalog', () async {
    final client = MockClient((_) async =>
        http.Response(_sample, 200, headers: {'etag': '"v1"'}));
    final fetched = await CatalogSource.fetch(haveCache: false, client: client);
    expect(fetched, isNotNull);
    expect(await CatalogSource.readCached(), isNull); // not saved yet
    await CatalogSource.commit(fetched!);
    expect(await CatalogSource.readCached(), _sample);
  });

  test('cached catalog is revalidated with ETag and 304 changes nothing',
      () async {
    final first = await CatalogSource.fetch(
      haveCache: false,
      client: MockClient((_) async =>
          http.Response(_sample, 200, headers: {'etag': '"v1"'})));
    await CatalogSource.commit(first!);
    String? sentEtag;
    final client = MockClient((request) async {
      sentEtag = request.headers['If-None-Match'];
      return http.Response('', 304);
    });
    // force bypasses the 6 h throttle for the test.
    final second = await CatalogSource.fetch(force: true, client: client);
    expect(sentEtag, '"v1"');
    expect(second, isNull);
    expect(await CatalogSource.readCached(), _sample);
  });

  test('checks are throttled and offline keeps the cache', () async {
    final first = await CatalogSource.fetch(
      haveCache: false,
      client: MockClient((_) async => http.Response(_sample, 200)));
    await CatalogSource.commit(first!);
    var calls = 0;
    final client = MockClient((_) async {
      calls++;
      return http.Response(_sample, 200);
    });
    expect(await CatalogSource.fetch(client: client), isNull);
    expect(calls, 0); // checked moments ago: no request at all
    final offline = MockClient((_) async => throw const SocketException('x'));
    expect(await CatalogSource.fetch(force: true, client: offline), isNull);
    expect(await CatalogSource.readCached(), _sample);
  });

  test('bad responses are ignored', () async {
    for (final response in [
      http.Response('', 200),
      http.Response('nope', 500),
    ]) {
      final fetched = await CatalogSource.fetch(
        haveCache: false, client: MockClient((_) async => response));
      expect(fetched, isNull);
    }
  });

  test('FilmStreamCatalog reads the cache; no network, no bundled asset',
      () async {
    final seeded = await CatalogSource.fetch(
      haveCache: false,
      client: MockClient((_) async => http.Response(_sample, 200)));
    await CatalogSource.commit(seeded!);
    FilmStreamCatalog.refresh();
    final entries = await FilmStreamCatalog.baseCatalog();
    expect(entries.map((e) => e.title), ['Alpha', 'Beta']);
    expect(entries.last.type, 'tv');
    expect(FilmStreamCatalog.baseUnavailable.value, isFalse);
  });
}
