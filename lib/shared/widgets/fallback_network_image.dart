import 'dart:typed_data';
import 'dart:ui' as ui;

import 'package:cached_network_image/cached_network_image.dart';
import 'package:cached_network_image_platform_interface/cached_network_image_platform_interface.dart'
    show ImageRenderMethodForWeb;
import 'package:flutter/material.dart';
import 'package:poke_team_dex/services/pokemon_resolved/self_hosted_sprites.dart';
import 'package:poke_team_dex/services/pokemon_resolved/sprite_url_builder.dart'
    show IconSource, iconSourceOf;

/// How [FallbackNetworkImage] scales Pokémon icons into its box (#231, #333).
enum IconScale {
  /// Plain [BoxFit] of the whole image — for artwork, sprites, etc.
  none,

  /// Crop every image to its opaque pixels and fit that to the box, so every
  /// Pokémon fills it. Used by team rows.
  fill,

  /// Keep the box icons' relative scale (big Pokémon big, small ones small)
  /// and bring every fallback to it: Sword/Shield icons are drawn at box-icon
  /// pixel scale, and other images (front sprites, Scarlet/Violet renders)
  /// are cropped and fitted to [kFallbackIconFill] of the box — about the
  /// size of a fully evolved Pokémon's box icon. Used by Pokédex icon lists
  /// and the move/item/ability cross-reference lists.
  relative,
}

/// Box icons share a 68×56 canvas; [IconScale.relative] draws Sword/Shield
/// icons (same art, 68×68 canvas) at the pixel scale this canvas would get.
const Size kBoxIconCanvas = Size(68, 56);

/// Rows of padding above a koenig menu icon's 68×56 box-icon area (#358).
const int kKoenigTopPadding = 12;

/// Fraction of the box a non-box-icon fallback is fitted to under
/// [IconScale.relative]. PokeSprite's Mega icons fill about 0.45–0.6 of the
/// canvas width and 0.45–0.5 of its height (measured, #333).
const double kFallbackIconFill = 0.5;

/// How the web build loads [url] (ignored on other platforms).
///
/// [CachedNetworkImage]'s default, [ImageRenderMethodForWeb.HtmlImage], decodes
/// through an `<img>` element into a single frame: an animated GIF (gen 2
/// Crystal, gen 5 Black/White front sprites) shows whichever frame the
/// element was on, as a still. GIFs are fetched as bytes instead, which the
/// engine decodes frame by frame. That fetch needs CORS; every GIF host the
/// app uses (the sprite service, raw.githubusercontent.com, Showdown) sends
/// it. Other images keep the `<img>` loader, which works without CORS.
@visibleForTesting
ImageRenderMethodForWeb webRenderMethodFor(String url) =>
    (Uri.tryParse(url)?.path.toLowerCase().endsWith('.gif') ?? false)
        ? ImageRenderMethodForWeb.HttpGet
        : ImageRenderMethodForWeb.HtmlImage;

/// A [CachedNetworkImage] that walks an ordered list of [urls], moving to the
/// next one whenever the current one fails to load (404, decode error, …).
/// [errorWidget] is shown only after every URL has failed.
///
/// Used for Pokémon icons: no single PokeAPI icon folder covers every variety
/// (see `iconUrlCandidates` in `sprite_url_builder.dart`), so callers pass
/// the icon candidates followed by any sprite fallbacks. [scale] controls how
/// icons from mixed sources are sized; see [IconScale].
///
/// Every self-hosted sprite URL (#358) is followed by its upstream copy
/// ([withUpstreamFallbacks]), so images keep loading when the sprite service
/// is down; a failed self-hosted URL is reported to [SpriteHostHealth].
class FallbackNetworkImage extends StatelessWidget {
  final List<String> urls;
  final double? width;
  final double? height;
  final BoxFit fit;
  final int? memCacheWidth;
  final int? memCacheHeight;
  final WidgetBuilder? placeholder;
  final WidgetBuilder errorWidget;
  final IconScale scale;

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
    this.scale = IconScale.none,
  });

  @override
  Widget build(BuildContext context) => _build(context, _dedupe(urls), 0);

  static List<String> _dedupe(List<String> urls) =>
      withUpstreamFallbacks(urls).toSet().toList();

  Widget _build(BuildContext context, List<String> list, int i) {
    if (i >= list.length) return errorWidget(context);
    final url = list[i];
    final layout = _layoutFor(url);
    return CachedNetworkImage(
      imageUrl: url,
      width: width,
      height: height,
      fit: fit,
      imageRenderMethodForWeb: webRenderMethodFor(url),
      // Custom layouts crop and/or upscale, so decode at native size — a
      // decode-time downscale would blur the pixel art first.
      memCacheWidth: layout == null ? memCacheWidth : null,
      memCacheHeight: layout == null ? memCacheHeight : null,
      imageBuilder: layout == null
          ? null
          : (ctx, provider) => _TrimmedImage(
              cacheKey: url,
              provider: provider,
              width: width,
              height: height,
              fit: fit,
              layout: layout,
            ),
      placeholder: placeholder == null ? null : (ctx, _) => placeholder!(ctx),
      errorWidget: (ctx, _, _) {
        SpriteHostHealth.reportFailure(url);
        return _build(ctx, list, i + 1);
      },
    );
  }

  /// null = plain [CachedNetworkImage] rendering.
  IconLayout? _layoutFor(String url) => switch (scale) {
    IconScale.none => null,
    IconScale.fill => const IconLayout.trim(1),
    IconScale.relative => switch (iconSourceOf(url)) {
      IconSource.boxIcon => null,
      IconSource.swshIcon => const IconLayout.pixelScale(kBoxIconCanvas),
      IconSource.koenigIcon => const IconLayout.cropTop(kKoenigTopPadding),
      IconSource.other => const IconLayout.trim(kFallbackIconFill),
    },
  };
}

/// How [_TrimmedImage] places an image in its box.
@immutable
class IconLayout {
  /// Crop to opaque pixels, then fit into [fill] × the box.
  final double fill;

  /// When set, skip cropping and draw at the pixel scale an image of this
  /// size would get when fitted to the box.
  final Size? pixelRef;

  /// When > 0, drop this many rows from the top (no opaque-pixel crop) and
  /// fit the rest to the box: a koenig icon becomes a 68×56 box icon.
  final int cropTop;

  const IconLayout.trim(this.fill) : pixelRef = null, cropTop = 0;
  const IconLayout.pixelScale(Size ref) : fill = 1, pixelRef = ref, cropTop = 0;
  const IconLayout.cropTop(this.cropTop) : fill = 1, pixelRef = null;

  bool get trims => pixelRef == null && cropTop == 0;

  /// The part of a [width]×[height] image to draw, before any opaque-pixel
  /// crop: everything, or everything below [cropTop].
  Rect sourceRect(int width, int height) => cropTop > 0 && height > cropTop
      ? Rect.fromLTRB(0, cropTop.toDouble(), width.toDouble(), height.toDouble())
      : Rect.fromLTWH(0, 0, width.toDouble(), height.toDouble());

  /// Size to draw a [src]-sized image (already cropped if [trims]) in [box].
  Size destinationSize(Size src, Size box, BoxFit fit) {
    final ref = pixelRef;
    if (ref != null) {
      final k = applyBoxFit(fit, ref, box).destination.width / ref.width;
      return src * k;
    }
    return applyBoxFit(fit, src, box * fill).destination;
  }

  @override
  bool operator ==(Object other) =>
      other is IconLayout &&
      other.fill == fill &&
      other.pixelRef == pixelRef &&
      other.cropTop == cropTop;

  @override
  int get hashCode => Object.hash(fill, pixelRef, cropTop);
}

/// Paints [provider] per [layout] — cropped to its opaque bounding box when
/// [IconLayout.trims]. Bounds are computed once per [cacheKey] and memoised;
/// icons are tiny, so the scan is cheap.
class _TrimmedImage extends StatefulWidget {
  final String cacheKey;
  final ImageProvider provider;
  final double? width;
  final double? height;
  final BoxFit fit;
  final IconLayout layout;

  const _TrimmedImage({
    required this.cacheKey,
    required this.provider,
    required this.width,
    required this.height,
    required this.fit,
    required this.layout,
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
    if (old.provider != widget.provider ||
        old.cacheKey != widget.cacheKey ||
        old.layout != widget.layout) {
      _resolve(force: true);
    }
  }

  void _resolve({bool force = false}) {
    final stream = widget.provider.resolve(
      createLocalImageConfiguration(context),
    );
    if (!force && stream.key == _stream?.key) return;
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
    final full = widget.layout.sourceRect(image.width, image.height);
    Rect? src = full;
    if (widget.layout.trims) {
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
          // Size.infinite → take the box's (bounded) max size, also when
          // the caller passes no width/height (Pokédex tiles).
          : CustomPaint(
              size: Size.infinite,
              painter: _TrimmedPainter(
                info.image,
                src,
                widget.fit,
                widget.layout,
              ),
            ),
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
  final IconLayout layout;

  _TrimmedPainter(this.image, this.src, this.fit, this.layout);

  @override
  void paint(Canvas canvas, Size size) {
    final dstSize = layout.destinationSize(src.size, size, fit);
    final dst = Alignment.center.inscribe(dstSize, Offset.zero & size);
    // Upscaled pixel art stays crisp; downscaled HD renders stay smooth.
    final upscaling = dstSize.width >= src.width;
    canvas.save();
    canvas.clipRect(Offset.zero & size);
    canvas.drawImageRect(
      image,
      src,
      dst,
      Paint()
        ..filterQuality = upscaling ? FilterQuality.none : FilterQuality.medium,
    );
    canvas.restore();
  }

  @override
  bool shouldRepaint(_TrimmedPainter old) =>
      old.image != image ||
      old.src != src ||
      old.fit != fit ||
      old.layout != layout;
}
