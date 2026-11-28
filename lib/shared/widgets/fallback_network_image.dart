import 'dart:typed_data';
import 'dart:ui' as ui;

import 'package:cached_network_image/cached_network_image.dart';
import 'package:flutter/material.dart';

/// A [CachedNetworkImage] that walks an ordered list of [urls], moving to the
/// next one whenever the current one fails to load (404, decode error, …).
/// [errorWidget] is shown only after every URL has failed.
///
/// Used for Pokémon icons: no single PokeAPI icon folder covers every variety
/// (see `iconUrlCandidates` in `sprite_url_builder.dart`), so callers pass
/// the icon candidates followed by any sprite fallbacks.
///
/// With [trimTransparent], the loaded image is cropped to its non-transparent
/// pixels before [fit] is applied, so every Pokémon fills the box regardless
/// of how much empty canvas its icon has ("fill" scale, #231). Used by team
/// rows; Pokédex lists keep the icons' relative scale.
class FallbackNetworkImage extends StatelessWidget {
  final List<String> urls;
  final double? width;
  final double? height;
  final BoxFit fit;
  final int? memCacheWidth;
  final int? memCacheHeight;
  final WidgetBuilder? placeholder;
  final WidgetBuilder errorWidget;
  final bool trimTransparent;

  const FallbackNetworkImage({
    super.key,
    required this.urls,
    required this.errorWidget,
    this.width,
    this.height,
    this.fit = BoxFit.contain,
    this.memCacheWidth,
    this.memCacheHeight,
    this.placeholder,
    this.trimTransparent = false,
  });

  @override
  Widget build(BuildContext context) => _build(context, _dedupe(urls), 0);

  static List<String> _dedupe(List<String> urls) =>
      urls.where((u) => u.isNotEmpty).toSet().toList();

  Widget _build(BuildContext context, List<String> list, int i) {
    if (i >= list.length) return errorWidget(context);
    return CachedNetworkImage(
      imageUrl: list[i],
      width: width,
      height: height,
      fit: fit,
      // Trimming crops then upscales, so decode at native size — a
      // decode-time downscale would blur the pixel art before the crop.
      memCacheWidth: trimTransparent ? null : memCacheWidth,
      memCacheHeight: trimTransparent ? null : memCacheHeight,
      imageBuilder: trimTransparent
          ? (ctx, provider) => _TrimmedImage(
              cacheKey: list[i],
              provider: provider,
              width: width,
              height: height,
              fit: fit,
            )
          : null,
      placeholder: placeholder == null ? null : (ctx, _) => placeholder!(ctx),
      errorWidget: (ctx, _, _) => _build(ctx, list, i + 1),
    );
  }
}

/// Paints [provider] cropped to its opaque bounding box. Bounds are computed
/// once per [cacheKey] and memoised — icons are tiny, so the scan is cheap.
class _TrimmedImage extends StatefulWidget {
  final String cacheKey;
  final ImageProvider provider;
  final double? width;
  final double? height;
  final BoxFit fit;
  const _TrimmedImage({
    required this.cacheKey,
    required this.provider,
    required this.width,
    required this.height,
    required this.fit,
  });

  /// cacheKey → opaque bounds (null entry = fully transparent / unreadable).
  static final Map<String, Rect?> _bounds = {};

  @override
  State<_TrimmedImage> createState() => _TrimmedImageState();
}

class _TrimmedImageState extends State<_TrimmedImage> {
  ImageStream? _stream;
  ImageStreamListener? _listener;
  ImageInfo? _info;
  Rect? _src;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _resolve();
  }

  @override
  void didUpdateWidget(_TrimmedImage old) {
    super.didUpdateWidget(old);
    if (old.provider != widget.provider || old.cacheKey != widget.cacheKey) {
      _resolve();
    }
  }

  void _resolve() {
    final stream = widget.provider.resolve(
      createLocalImageConfiguration(context),
    );
    if (stream.key == _stream?.key) return;
    _unlisten();
    _stream = stream;
    _listener = ImageStreamListener(_onImage);
    stream.addListener(_listener!);
  }

  void _unlisten() {
    if (_listener != null) _stream?.removeListener(_listener!);
    _listener = null;
  }

  Future<void> _onImage(ImageInfo info, bool _) async {
    _info?.dispose();
    _info = info;
    final image = info.image;
    final full = Rect.fromLTWH(
      0,
      0,
      image.width.toDouble(),
      image.height.toDouble(),
    );
    Rect? src;
    if (_TrimmedImage._bounds.containsKey(widget.cacheKey)) {
      src = _TrimmedImage._bounds[widget.cacheKey];
    } else {
      final data = await image.toByteData(format: ui.ImageByteFormat.rawRgba);
      src = data == null
          ? null
          : opaqueBounds(
              data.buffer.asUint8List(data.offsetInBytes, data.lengthInBytes),
              image.width,
              image.height,
            );
      _TrimmedImage._bounds[widget.cacheKey] = src;
    }
    if (!mounted) return;
    setState(() => _src = src ?? full);
  }

  @override
  void dispose() {
    _unlisten();
    _info?.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final info = _info;
    final src = _src;
    return SizedBox(
      width: widget.width,
      height: widget.height,
      child: info == null || src == null
          ? null
          : CustomPaint(painter: _TrimmedPainter(info.image, src, widget.fit)),
    );
  }
}

/// Bounding box of the pixels in a raw RGBA buffer whose alpha exceeds 8, or
/// null when the image is fully transparent. Used to crop icon padding.
@visibleForTesting
Rect? opaqueBounds(Uint8List rgba, int width, int height) {
  var minX = width, minY = height, maxX = -1, maxY = -1;
  for (var y = 0; y < height; y++) {
    final row = y * width * 4;
    for (var x = 0; x < width; x++) {
      if (rgba[row + x * 4 + 3] > 8) {
        if (x < minX) minX = x;
        if (x > maxX) maxX = x;
        if (y < minY) minY = y;
        if (y > maxY) maxY = y;
      }
    }
  }
  if (maxX < 0) return null;
  return Rect.fromLTRB(
    minX.toDouble(),
    minY.toDouble(),
    maxX + 1.0,
    maxY + 1.0,
  );
}

class _TrimmedPainter extends CustomPainter {
  final ui.Image image;
  final Rect src;
  final BoxFit fit;

  _TrimmedPainter(this.image, this.src, this.fit);

  @override
  void paint(Canvas canvas, Size size) {
    final fitted = applyBoxFit(fit, src.size, size).destination;
    final dst = Alignment.center.inscribe(fitted, Offset.zero & size);
    // Upscaled pixel art stays crisp; downscaled HD renders stay smooth.
    final upscaling = fitted.width >= src.width;
    canvas.drawImageRect(
      image,
      src,
      dst,
      Paint()
        ..filterQuality = upscaling ? FilterQuality.none : FilterQuality.medium,
    );
  }

  @override
  bool shouldRepaint(_TrimmedPainter old) =>
      old.image != image || old.src != src || old.fit != fit;
}
