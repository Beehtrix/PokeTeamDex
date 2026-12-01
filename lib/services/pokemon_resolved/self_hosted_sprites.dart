/// Self-hosted sprite URLs (#244, #358) and their upstream copies.
///
/// With the sprite service on, the backend's `SpriteUrlsFull` points at
/// `<sprites host>/files/<source>/<revision>/<path>`. For a git source the
/// revision is the first 12 characters of the upstream commit, so
/// [upstreamSpriteUrl] gives the byte-identical file on GitHub at that commit;
/// for Showdown (revision = import date) it's the file on Showdown today.
/// Image widgets try it after the self-hosted URL, so a stopped sprite service
/// (or a whole server outage, with responses still cached in Hive) never
/// leaves a broken image.
library;

/// Sprite service source → GitHub repo. Must match `sprites/app/importers/sources.py`.
const Map<String, String> kSelfHostedGitSources = {
  'pokeapi': 'PokeAPI/sprites',
  'pokesprite': 'msikma/pokesprite',
  'bamq': 'bamq/pokemon-sprites',
  'koenig': 'koenigderluegner/pokemon-sprites',
};

const String _kShowdownSprites = 'https://play.pokemonshowdown.com/sprites';

final RegExp _kSelfHostedPath = RegExp(r'/files/([a-z][a-z-]*)/([^/]+)/(.+)$');

/// The upstream copy of a self-hosted sprite [url], or null for any other URL.
String? upstreamSpriteUrl(String url) {
  final m = _kSelfHostedPath.firstMatch(url);
  if (m == null) return null;
  final source = m.group(1)!;
  final revision = m.group(2)!;
  final path = m.group(3)!;
  final repo = kSelfHostedGitSources[source];
  if (repo != null) return 'https://raw.githubusercontent.com/$repo/$revision/$path';
  if (source == 'showdown') return '$_kShowdownSprites/$path';
  return null;
}

bool isSelfHostedSprite(String url) => upstreamSpriteUrl(url) != null;

/// [urls] in order, each self-hosted URL followed by its upstream copy.
/// While [SpriteHostHealth] has the self-hosted host marked down, the
/// upstream copy goes first instead. Nulls and empties are dropped.
List<String> withUpstreamFallbacks(Iterable<String?> urls) => [
      for (final url in urls)
        if (url != null && url.isNotEmpty)
          ...switch (upstreamSpriteUrl(url)) {
            null => [url],
            final up when SpriteHostHealth.isDown(url) => [up, url],
            final up => [url, up],
          },
    ];

/// Remembers, for a minute, that a sprite host failed to deliver an image.
///
/// When the whole server is offline, a self-hosted URL can take until the
/// OS connect timeout to fail, per image. After the first failure the other
/// images go straight to their upstream copy instead. Any failure counts
/// (also a 404): the upstream copy is the same file, so the worst case is a
/// minute of GitHub-served images that look the same.
class SpriteHostHealth {
  SpriteHostHealth._();

  static const Duration cooldown = Duration(seconds: 60);
  static final Map<String, DateTime> _failedAt = {};

  /// Replaceable in tests.
  static DateTime Function() now = DateTime.now;

  static String? _host(String url) {
    final uri = Uri.tryParse(url);
    return uri == null || uri.authority.isEmpty ? null : uri.authority;
  }

  /// Call when [url] failed to load; ignored for non-self-hosted URLs.
  static void reportFailure(String url) {
    if (!isSelfHostedSprite(url)) return;
    final host = _host(url);
    if (host != null) _failedAt[host] = now();
  }

  static bool isDown(String url) {
    final host = _host(url);
    final at = host == null ? null : _failedAt[host];
    return at != null && now().difference(at) < cooldown;
  }

  static void reset() => _failedAt.clear();
}
