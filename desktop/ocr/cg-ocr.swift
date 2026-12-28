// cg-ocr — CanonGraph's OCR helper: Apple Vision (VNRecognizeTextRequest), nothing else.
//
// WHY A SEPARATE SWIFT BINARY (and not objc2-vision inside the Tauri shell):
//   * The ENGINE owns extraction. A helper the engine shells out to works identically from the
//     desktop app, the CLI and the MCP server; a Tauri-side service would only exist while the
//     window is open, and would need a second authenticated loopback channel into the shell.
//   * Vision is a Swift/ObjC API with completion blocks and value-type geometry; the first-party
//     language is the one with the fewest ways to get the bridging subtly wrong.
//   * Crash isolation: a Vision/CoreGraphics fault on a hostile PDF kills this process, not the
//     engine or the app.
//   * Packaging is the llama-server pattern the build already has: one Mach-O, built by `swiftc`
//     (Xcode CLT, already required for cargo on macOS), staged next to the frozen engine, signed
//     with the bundle. It links only system frameworks, so there is no dylib to forget.
//
// PROTOCOL. The engine writes the file's BYTES on stdin (never a path — the helper opens nothing
// the engine did not already read) and names the kind:
//
//   cg-ocr --kind pdf [--pages 1,3,4] [--max-pages N]     < document.pdf
//   cg-ocr --kind image                                    < scan.heic
//   cg-ocr --version
//
// stdout is ONE JSON object:
//   {"ok":true,"engine":"apple-vision","revision":3,
//    "pages":[{"page":1,"width":2550,"height":3300,
//              "lines":[{"text":"…","conf":0.98,"bbox":[x,y,w,h]}]}]}
// `bbox` is normalised to the page AS DISPLAYED (rotation applied), origin TOP-LEFT, 0…1.
// Failure is {"ok":false,"error":"…","reason":"…"} with a non-zero exit.
import CoreGraphics
import Foundation
import ImageIO
import Vision

let helperVersion = "cg-ocr 1"
// Vision's accurate recogniser gains nothing past ~300 dpi on a letter page and its time grows
// with pixel count; cap the long side so a poster-sized PDF page cannot take minutes.
let targetDPI: CGFloat = 300
let maxLongSide: CGFloat = 4200

func emit(_ obj: [String: Any], code: Int32) -> Never {
    if let data = try? JSONSerialization.data(withJSONObject: obj, options: [.sortedKeys]) {
        FileHandle.standardOutput.write(data)
        FileHandle.standardOutput.write("\n".data(using: .utf8)!)
    }
    exit(code)
}

func fail(_ message: String, reason: String) -> Never {
    emit(["ok": false, "error": message, "reason": reason], code: 2)
}

struct Args {
    var kind = ""
    var pages: Set<Int>? = nil
    var maxPages = 200
    var languages: [String] = []
}

func parseArgs() -> Args {
    var a = Args()
    var it = CommandLine.arguments.dropFirst().makeIterator()
    while let arg = it.next() {
        switch arg {
        case "--version":
            emit(["ok": true, "version": helperVersion, "engine": "apple-vision"], code: 0)
        case "--kind":
            a.kind = it.next() ?? ""
        case "--pages":
            let spec = it.next() ?? ""
            a.pages = Set(spec.split(separator: ",").compactMap { Int($0.trimmingCharacters(in: .whitespaces)) })
        case "--max-pages":
            a.maxPages = Int(it.next() ?? "") ?? a.maxPages
        case "--languages":
            a.languages = (it.next() ?? "").split(separator: ",").map(String.init)
        default:
            fail("unknown argument \(arg)", reason: "usage")
        }
    }
    if a.kind != "pdf" && a.kind != "image" {
        fail("--kind pdf|image is required", reason: "usage")
    }
    return a
}

/// Recognise text in one image. Lines come back in READING ORDER: Vision's observation order is
/// not guaranteed, so they are sorted top-to-bottom, and lines whose vertical extents overlap
/// (one visual row) left-to-right.
func recognize(_ image: CGImage, orientation: CGImagePropertyOrientation, languages: [String]) throws -> [[String: Any]] {
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.usesLanguageCorrection = true
    if #available(macOS 13.0, *) {
        request.automaticallyDetectsLanguage = languages.isEmpty
    }
    if !languages.isEmpty {
        request.recognitionLanguages = languages
    }
    let handler = VNImageRequestHandler(cgImage: image, orientation: orientation, options: [:])
    try handler.perform([request])
    let observations = request.results ?? []

    struct Row { var text: String; var conf: Float; var x: CGFloat; var top: CGFloat; var w: CGFloat; var h: CGFloat }
    var rows: [Row] = []
    for obs in observations {
        guard let best = obs.topCandidates(1).first else { continue }
        let text = best.string.trimmingCharacters(in: .whitespacesAndNewlines)
        if text.isEmpty { continue }
        let b = obs.boundingBox            // normalised, origin BOTTOM-left
        rows.append(Row(text: text, conf: best.confidence, x: b.minX, top: 1 - b.maxY, w: b.width, h: b.height))
    }
    rows.sort { a, b in
        // Same visual row when the vertical overlap is more than half the shorter line's height.
        let overlap = min(a.top + a.h, b.top + b.h) - max(a.top, b.top)
        if overlap > 0.5 * min(a.h, b.h) { return a.x < b.x }
        return a.top < b.top
    }
    return rows.map { r in
        ["text": r.text, "conf": Double((r.conf * 1000).rounded() / 1000),
         "bbox": [r.x, r.top, r.w, r.h].map { Double(($0 * 10000).rounded() / 10000) }]
    }
}

func revision() -> Int {
    return VNRecognizeTextRequest.currentRevision
}

func renderPage(_ page: CGPDFPage) -> CGImage? {
    let box = page.getBoxRect(.mediaBox)
    let rotated = page.rotationAngle % 180 != 0
    let w = rotated ? box.height : box.width
    let h = rotated ? box.width : box.height
    if w <= 0 || h <= 0 { return nil }
    var scale = targetDPI / 72
    if max(w, h) * scale > maxLongSide { scale = maxLongSide / max(w, h) }
    let pw = Int((w * scale).rounded()), ph = Int((h * scale).rounded())
    guard let ctx = CGContext(data: nil, width: pw, height: ph, bitsPerComponent: 8, bytesPerRow: 0,
                              space: CGColorSpaceCreateDeviceGray(),
                              bitmapInfo: CGImageAlphaInfo.none.rawValue) else { return nil }
    ctx.setFillColor(gray: 1, alpha: 1)
    ctx.fill(CGRect(x: 0, y: 0, width: pw, height: ph))
    ctx.interpolationQuality = .high
    ctx.scaleBy(x: scale, y: scale)
    // getDrawingTransform never scales UP, so draw into a rect the size of the (rotated) box and
    // let the context's scale do the enlarging; the transform then only handles rotation + origin.
    ctx.concatenate(page.getDrawingTransform(.mediaBox, rect: CGRect(x: 0, y: 0, width: w, height: h),
                                             rotate: 0, preserveAspectRatio: true))
    ctx.drawPDFPage(page)
    return ctx.makeImage()
}

let args = parseArgs()
let input = FileHandle.standardInput.readDataToEndOfFile()
if input.isEmpty { fail("no bytes on stdin", reason: "empty_input") }

var pagesOut: [[String: Any]] = []
var skipped: [Int] = []
do {
    if args.kind == "pdf" {
        guard let provider = CGDataProvider(data: input as CFData),
              let doc = CGPDFDocument(provider) else {
            fail("not a readable PDF", reason: "bad_pdf")
        }
        if doc.isEncrypted && !doc.unlockWithPassword("") {
            fail("the PDF is password-protected", reason: "encrypted")
        }
        let count = doc.numberOfPages
        var done = 0
        for n in 1...max(count, 1) where count > 0 {
            if let wanted = args.pages, !wanted.contains(n) { continue }
            if done >= args.maxPages { skipped.append(n); continue }
            guard let page = doc.page(at: n), let image = renderPage(page) else {
                skipped.append(n); continue
            }
            let lines = try autoreleasepool { try recognize(image, orientation: .up, languages: args.languages) }
            pagesOut.append(["page": n, "width": image.width, "height": image.height, "lines": lines])
            done += 1
        }
    } else {
        guard let src = CGImageSourceCreateWithData(input as CFData, nil) else {
            fail("not a readable image", reason: "bad_image")
        }
        let count = CGImageSourceGetCount(src)
        if count == 0 { fail("the image has no frames", reason: "bad_image") }
        // A multi-page TIFF is a scanned document: every frame is a page.
        for i in 0..<count {
            if i >= args.maxPages { skipped.append(i + 1); continue }
            guard let image = CGImageSourceCreateImageAtIndex(src, i, nil) else { skipped.append(i + 1); continue }
            var orientation = CGImagePropertyOrientation.up
            if let props = CGImageSourceCopyPropertiesAtIndex(src, i, nil) as? [CFString: Any],
               let raw = props[kCGImagePropertyOrientation] as? UInt32,
               let o = CGImagePropertyOrientation(rawValue: raw) {
                orientation = o
            }
            let lines = try autoreleasepool { try recognize(image, orientation: orientation, languages: args.languages) }
            pagesOut.append(["page": i + 1, "width": image.width, "height": image.height, "lines": lines])
        }
    }
} catch {
    fail("Vision could not read this file: \(error.localizedDescription)", reason: "vision_error")
}

emit(["ok": true, "engine": "apple-vision", "version": helperVersion, "revision": revision(),
      "pages": pagesOut, "skipped_pages": skipped], code: 0)
