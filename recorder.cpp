// Window-only RA2 QA recorder. The sink has one video stream and no audio.
#define NOMINMAX
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <mfapi.h>
#include <mfidl.h>
#include <mfreadwrite.h>
#include <wincodec.h>
#include <d3d11_4.h>
#include <winrt/Windows.Foundation.h>
#include <winrt/Windows.Graphics.Capture.h>
#include <winrt/Windows.Graphics.DirectX.Direct3D11.h>
#include <windows.graphics.capture.interop.h>
#include <windows.graphics.directx.direct3d11.interop.h>
#include <algorithm>
#include <cerrno>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <cwchar>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <stdexcept>
#include <string>
#include <string_view>
#include <thread>
#include <vector>

namespace {
namespace fs = std::filesystem;
using winrt::check_hresult;
using winrt::com_ptr;
using winrt::check_bool;
using namespace std::chrono_literals;
using namespace winrt::Windows::Graphics::Capture;
using namespace winrt::Windows::Graphics::DirectX;
using Clock = std::chrono::steady_clock;
constexpr UINT width = 1280, height = 720, fps = 12;
constexpr DWORD plane = width * height, bytes = plane * 3 / 2;
using Pixels = std::vector<BYTE>;

// Look for a small patch of color in packed NV12. Black is Y=16, UV=128.
// Require a visible span on several scanlines, not two edges or an isolated cursor.
// Sample the sides too: a dark map can still have a visible control panel.
bool hasPicture(const BYTE* nv12, UINT marginX, UINT marginY) noexcept {
    unsigned lines = 0;
    for (UINT y = marginY; y < height - marginY; y += 8) {
        auto luma = nv12 + y * width;
        auto uv = nv12 + plane + (y / 2) * width;
        unsigned run = 0;
        for (UINT x = (marginX + 1) & ~1u; x < width - marginX; x += 8) {
            const bool lit = luma[x] > 18 || std::abs(uv[x] - 128) > 2 || std::abs(uv[x + 1] - 128) > 2;
            run = lit ? run + 1 : 0;
            if (run == 6) {
                if (++lines == 3) return true;
                break;
            }
        }
    }
    return false;
}

// Fit the entire BGRA window inside the stream, with black letterboxing.
// H.264 accepts NV12 directly. Each pair of rows shares one row of UV samples.
bool convert(const BYTE* src, UINT pitch, UINT w, UINT h, Pixels& nv12) {
    const double scale = std::min(double(width) / w, double(height) / h);
    const UINT cols = std::max(2u, UINT(w * scale) & ~1u);
    const UINT rows = std::max(2u, UINT(h * scale) & ~1u);
    const UINT left = ((width - cols) / 2) & ~1u, top = ((height - rows) / 2) & ~1u;
    std::fill_n(nv12.data(), plane, BYTE{16});
    std::fill_n(nv12.data() + plane, plane / 2, BYTE{128});
    for (UINT y = 0; y < rows; y += 2) {
        auto uv = nv12.data() + plane + (y + top) / 2 * width + left;
        auto luma = nv12.data() + (y + top) * width + left;
        for (UINT x = 0; x < cols; x += 2) {
            int u = 0, v = 0;
            for (UINT j = 0; j < 2; ++j) {
                auto row = src + ((y + j) * h / rows) * pitch;
                for (UINT i = 0; i < 2; ++i) {
                    auto p = row + ((x + i) * w / cols) * 4;
                    int b = p[0], g = p[1], r = p[2];
                    luma[x + i + j * width] = BYTE(16 + ((66*r + 129*g + 25*b + 128) >> 8));
                    u += -38*r - 74*g + 112*b;
                    v += 112*r - 94*g - 18*b;
                }
            }
            uv[x] = BYTE(128 + ((u + 512) >> 10));
            uv[x + 1] = BYTE(128 + ((v + 512) >> 10));
        }
    }
    // Inset the fitted window to exclude its title bar and borders.
    return hasPicture(nv12.data(), left + cols / 32, top + rows / 8);
}

com_ptr<IMFMediaType> format(GUID subtype) {
    com_ptr<IMFMediaType> type;
    check_hresult(MFCreateMediaType(type.put()));
    check_hresult(type->SetGUID(MF_MT_MAJOR_TYPE, MFMediaType_Video));
    check_hresult(type->SetGUID(MF_MT_SUBTYPE, subtype));
    check_hresult(type->SetUINT32(MF_MT_INTERLACE_MODE, MFVideoInterlace_Progressive));
    check_hresult(MFSetAttributeSize(type.get(), MF_MT_FRAME_SIZE, width, height));
    check_hresult(MFSetAttributeRatio(type.get(), MF_MT_FRAME_RATE, fps, 1));
    check_hresult(MFSetAttributeRatio(type.get(), MF_MT_PIXEL_ASPECT_RATIO, 1, 1));
    return type;
}

class Video {
    com_ptr<IMFSinkWriter> writer;
    DWORD stream = 0;
    LONGLONG count = 0;
    static LONGLONG timestamp(LONGLONG i) { return i * 10'000'000 / fps; }
public:
    explicit Video(const fs::path& file) {
        check_hresult(MFCreateSinkWriterFromURL(file.c_str(), nullptr, nullptr, writer.put()));
        auto output = format(MFVideoFormat_H264);
        check_hresult(output->SetUINT32(MF_MT_AVG_BITRATE, 4'000'000));
        check_hresult(writer->AddStream(output.get(), &stream));
        check_hresult(writer->SetInputMediaType(stream, format(MFVideoFormat_NV12).get(), nullptr));
        check_hresult(writer->BeginWriting());
    }
    void write(const Pixels& frame) {
        com_ptr<IMFMediaBuffer> buffer;
        check_hresult(MFCreateMemoryBuffer(bytes, buffer.put()));
        BYTE* dest = nullptr;
        check_hresult(buffer->Lock(&dest, nullptr, nullptr));
        std::memcpy(dest, frame.data(), bytes);
        check_hresult(buffer->Unlock());
        check_hresult(buffer->SetCurrentLength(bytes));
        com_ptr<IMFSample> sample;
        check_hresult(MFCreateSample(sample.put()));
        check_hresult(sample->AddBuffer(buffer.get()));
        check_hresult(sample->SetSampleTime(timestamp(count)));
        check_hresult(sample->SetSampleDuration(timestamp(count + 1) - timestamp(count)));
        check_hresult(writer->WriteSample(stream, sample.get()));
        ++count;
    }
    void finish() {
        check_hresult(writer->Finalize());
        writer = nullptr;
    }
};

bool preview(const fs::path& dir, Pixels& source, UINT w, UINT h) {
    const auto temp = dir / "preview.tmp";
    // Publish complete PNGs only. The window's alpha channel may be unused.
    for (size_t i = 3; i < source.size(); i += 4) source[i] = 255;
    {
        auto factory = winrt::create_instance<IWICImagingFactory>(CLSID_WICImagingFactory);
        com_ptr<IWICStream> file;
        check_hresult(factory->CreateStream(file.put()));
        check_hresult(file->InitializeFromFilename(temp.c_str(), GENERIC_WRITE));
        com_ptr<IWICBitmapEncoder> encoder;
        check_hresult(factory->CreateEncoder(GUID_ContainerFormatPng, nullptr, encoder.put()));
        check_hresult(encoder->Initialize(file.get(), WICBitmapEncoderNoCache));
        com_ptr<IWICBitmapFrameEncode> frame;
        check_hresult(encoder->CreateNewFrame(frame.put(), nullptr));
        check_hresult(frame->Initialize(nullptr));
        check_hresult(frame->SetSize(w, h));
        auto formatId = GUID_WICPixelFormat32bppBGRA;
        check_hresult(frame->SetPixelFormat(&formatId));
        if (formatId != GUID_WICPixelFormat32bppBGRA) throw std::runtime_error("Unsupported PNG format.");
        check_hresult(frame->WritePixels(h, w * 4, w * h * 4, source.data()));
        check_hresult(frame->Commit());
        check_hresult(encoder->Commit());
    }
    if (MoveFileExW(temp.c_str(), (dir / "preview.png").c_str(), MOVEFILE_REPLACE_EXISTING)) return true;
    auto error = GetLastError();
    // A preview reader may hold the old file open. Retry on the next frame.
    if (error == ERROR_ACCESS_DENIED || error == ERROR_SHARING_VIOLATION) return false;
    throw winrt::hresult_error(HRESULT_FROM_WIN32(error));
}

// The video repeats the last frame while the window delivers nothing, so its
// frame count shows wall-clock time, not that the capture stayed live. This
// record keeps the two apart: how many samples came from a fresh frame, the
// longest stretch without one, and how old the frame behind each screenshot was.
// Times are milliseconds after the first video sample.
class Liveness {
    struct Shot { std::string label; long long age; bool black; };
    std::vector<Shot> shots;
    long long samples = 0, frames = 0, last = 0, end = 0, gap = 0, gapAt = 0;
    long long nonblack = 0;
    bool black = true;
    void close(long long ms) {
        if (ms - last > gap) {
            gap = ms - last;
            gapAt = last;
        }
    }
public:
    void fresh(long long ms, bool picture) {
        close(ms);
        last = ms;
        ++frames;
        if (picture) ++nonblack;
        black = !picture;
    }
    void sample(long long ms) {
        end = ms;
        ++samples;
    }
    // `label` is already limited to letters, digits, '_' and '-'.
    void screenshot(const std::string& label, long long ms) { shots.push_back({label, ms - last, black}); }
    // Extra Evidence beside game.mp4. A failure here must not fail the recording.
    void publish(const fs::path& dir) noexcept {
        try {
            close(end);
            const auto temp = dir / "capture.tmp";
            std::ofstream out(temp, std::ios::binary);
            out << "{\n  \"version\": 1,\n  \"samples\": " << samples << ",\n  \"fresh\": " << frames
                << ",\n  \"nonblack\": " << nonblack
                << ",\n  \"duration_ms\": " << end << ",\n  \"longest_gap_ms\": " << gap
                << ",\n  \"longest_gap_at_ms\": " << gapAt << ",\n  \"screenshots\": [";
            for (size_t i = 0; i < shots.size(); ++i)
                out << (i ? "," : "") << "\n    {\"label\": \"" << shots[i].label << "\", \"age_ms\": " << shots[i].age
                    << ", \"black\": " << (shots[i].black ? "true" : "false") << "}";
            out << (shots.empty() ? "]\n}\n" : "\n  ]\n}\n");
            out.close();
            if (!out || !MoveFileExW(temp.c_str(), (dir / "capture.json").c_str(), MOVEFILE_REPLACE_EXISTING))
                std::fprintf(stderr, "Recorder: cannot publish capture.json.\n");
        } catch (...) {
            std::fprintf(stderr, "Recorder: cannot publish capture.json.\n");
        }
    }
};

UINT_PTR number(const wchar_t* arg, UINT_PTR limit) {
    if (!*arg || std::wcsspn(arg, L"0123456789") != std::wcslen(arg)) throw std::runtime_error("Expected decimal digits.");
    errno = 0;
    auto value = std::wcstoull(arg, nullptr, 10);
    if (errno || !value || value > limit) throw std::runtime_error("Out of range argument.");
    return value;
}

bool belongsTo(HWND window, DWORD pid, HANDLE process) {
    DWORD owner = 0;
    return GetWindowThreadProcessId(window, &owner) && owner == pid &&
        WaitForSingleObject(process, 0) == WAIT_TIMEOUT;
}

winrt::handle gameProcess(HWND window, DWORD pid) {
    winrt::handle process{OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, FALSE, pid)};
    if (!process) winrt::throw_last_error();
    wchar_t name[32768];
    DWORD length = DWORD(std::size(name));
    check_bool(QueryFullProcessImageNameW(process.get(), 0, name, &length));
    if (_wcsicmp(fs::path(name).filename().c_str(), L"gamemd.exe") != 0 || !belongsTo(window, pid, process.get()))
        throw std::runtime_error("Expected a window belonging to the specified gamemd.exe PID.");
    return process;
}

struct Capture {
    com_ptr<ID3D11Device> device;
    com_ptr<ID3D11DeviceContext> context;
    com_ptr<ID3D11Texture2D> staging;
    Direct3D11::IDirect3DDevice projected{nullptr};
    Direct3D11CaptureFramePool pool{nullptr};
    GraphicsCaptureSession session{nullptr};
    winrt::Windows::Graphics::SizeInt32 size{};
    static constexpr auto bgra = DirectXPixelFormat::B8G8R8A8UIntNormalized;
    Pixels source;

    Capture(HWND window, DWORD pid, HANDLE process) {
        if (!GraphicsCaptureSession::IsSupported()) throw std::runtime_error("Windows Graphics Capture unavailable.");
        check_hresult(D3D11CreateDevice(nullptr, D3D_DRIVER_TYPE_HARDWARE, nullptr, D3D11_CREATE_DEVICE_BGRA_SUPPORT,
            nullptr, 0, D3D11_SDK_VERSION, device.put(), nullptr, context.put()));
        context.as<ID3D11Multithread>()->SetMultithreadProtected(TRUE);
        com_ptr<IInspectable> inspectable;
        check_hresult(CreateDirect3D11DeviceFromDXGIDevice(device.as<IDXGIDevice>().get(), inspectable.put()));
        projected = inspectable.as<Direct3D11::IDirect3DDevice>();
        auto interop = winrt::get_activation_factory<GraphicsCaptureItem, IGraphicsCaptureItemInterop>();
        GraphicsCaptureItem item{nullptr};
        check_hresult(interop->CreateForWindow(window, winrt::guid_of<GraphicsCaptureItem>(), winrt::put_abi(item)));
        if (!belongsTo(window, pid, process)) throw std::runtime_error("Game window changed.");
        size = item.Size();
        pool = Direct3D11CaptureFramePool::CreateFreeThreaded(projected, bgra, 2, size);
        session = pool.CreateCaptureSession(item);
        session.StartCapture();
    }

    bool read() {
        auto frame = pool.TryGetNextFrame();
        if (!frame) return false;
        if (auto latest = pool.TryGetNextFrame()) frame = std::move(latest);
        auto current = frame.ContentSize();
        if (current.Width <= 0 || current.Height <= 0) return false;
        if (current.Width != size.Width || current.Height != size.Height) {
            frame.Close();
            staging = nullptr;
            pool.Recreate(projected, bgra, 2, current);
            size = current;
            return false;
        }
        using Access = ::Windows::Graphics::DirectX::Direct3D11::IDirect3DDxgiInterfaceAccess;
        auto access = frame.Surface().as<Access>();
        com_ptr<ID3D11Texture2D> texture;
        check_hresult(access->GetInterface(__uuidof(ID3D11Texture2D), texture.put_void()));
        const UINT w = UINT(size.Width), h = UINT(size.Height);
        D3D11_TEXTURE2D_DESC desc{};
        texture->GetDesc(&desc);
        if (desc.Width < w || desc.Height < h || desc.Format != DXGI_FORMAT_B8G8R8A8_UNORM) {
            std::fprintf(stderr,"Texture %ux%u format %u, content %ux%u\n",
                desc.Width,desc.Height,UINT(desc.Format),w,h);
            throw std::runtime_error("Unexpected capture texture.");
        }
        if (!staging) {
            // WGC can pad the underlying texture. Copy just the visible window.
            desc.Width = w;
            desc.Height = h;
            desc.Usage = D3D11_USAGE_STAGING;
            desc.BindFlags = desc.MiscFlags = 0;
            desc.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
            check_hresult(device->CreateTexture2D(&desc, nullptr, staging.put()));
            source.resize(size_t(w) * h * 4);
        }
        D3D11_BOX visible{0,0,0,w,h,1};
        context->CopySubresourceRegion(staging.get(),0,0,0,0,texture.get(),0,&visible);
        D3D11_MAPPED_SUBRESOURCE map{};
        check_hresult(context->Map(staging.get(), 0, D3D11_MAP_READ, 0, &map));
        for (UINT y = 0; y < h; ++y)
            std::memcpy(source.data() + y * w * 4, static_cast<BYTE*>(map.pData) + y * map.RowPitch, w * 4);
        context->Unmap(staging.get(), 0);
        return true;
    }
};

bool validScreenshotLabel(std::string_view label) {
    return !label.empty() && label != "-" && label.size() <= 24 &&
           label.find_first_not_of("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-") ==
               std::string_view::npos;
}

// Reads and consumes screenshot.request when present. An invalid label is logged
// and removed without aborting the recording.
bool pollScreenshotRequest(const fs::path& request, std::string& pending) {
    std::error_code ec;
    if (!fs::exists(request, ec)) return false;
    std::ifstream file(request);
    std::string label;
    const bool hasToken = bool(file >> label);
    if (!hasToken && fs::file_size(request, ec) == 0) return false; // writer still flushing
    file.close();
    fs::remove(request, ec);
    if (!hasToken || !validScreenshotLabel(label)) {
        std::fprintf(stderr, "Recorder: ignoring invalid screenshot label.\n");
        return false;
    }
    pending = std::move(label);
    return true;
}

void saveScreenshot(const fs::path& dir, const std::string& label) {
    fs::copy_file(dir / "preview.png", dir / ("step-" + label + ".png"), fs::copy_options::overwrite_existing);
}

void record(HWND window, DWORD pid, const fs::path& dir, UINT seconds) {
    auto process = gameProcess(window, pid);
    fs::create_directories(dir);
    const auto stop = dir / "recording.stop", request = dir / "screenshot.request", ready = dir / "recording.ready";
    if (fs::exists(stop) || fs::exists(ready) || fs::exists(dir / "game.mp4"))
        throw std::runtime_error("Use a fresh recording directory.");
    Capture capture(window, pid, process.get());
    Video video(dir / "game.mp4");
    Pixels pixels(bytes);
    auto start = Clock::now(), next = start, lastPreview = start;
    UINT w = 0, h = 0;
    auto deadline = start + std::chrono::seconds(seconds);
    bool started = false;
    std::string pending;
    auto captureAfter=start;
    Liveness live;
    auto origin = start;
    auto finish = [&] {
        video.finish();
        live.publish(dir);
    };
    try {
        while (Clock::now() < deadline && belongsTo(window, pid, process.get()) && !fs::exists(stop)) {
            const bool fresh = capture.read();
            if (!fresh && !started) {
                if (Clock::now() - start > 10s) break;
                std::this_thread::sleep_for(10ms);
                continue;
            }
            // Static windows need repeated samples to preserve wall-clock duration.
            if (!started) origin = Clock::now();
            const long long at = std::chrono::duration_cast<std::chrono::milliseconds>(Clock::now() - origin).count();
            if (fresh) {
                w = UINT(capture.size.Width);
                h = UINT(capture.size.Height);
                live.fresh(at, convert(capture.source.data(), w * 4, w, h, pixels));
            }
            // The game requests a snapshot just before its frame is presented.
            // Wait for the compositor rather than saving the previous frame.
            if (pending.empty() && pollScreenshotRequest(request, pending)) {
                captureAfter = Clock::now() + 90ms;
            }
            const bool requested = !pending.empty() && Clock::now()>=captureAfter;
            if (!started || requested || (fresh && Clock::now() - lastPreview >= 1s)) {
                if (preview(dir, capture.source, w, h)) {
                    if (requested) {
                        saveScreenshot(dir, pending);
                        live.screenshot(pending, at);
                        pending.clear();
                    }
                    lastPreview = Clock::now();
                } else if (!started) {
                    throw std::runtime_error("Cannot publish initial preview.png.");
                }
            }
            video.write(pixels);
            live.sample(at);
            if (!started) {
                std::ofstream marker(ready);
                marker << GetTickCount64() << "\n";
                marker.close();
                if (!marker) throw std::runtime_error("Cannot publish recording.ready.");
                started = true;
                next = Clock::now();
            }
            next += 1'000'000'000ns / fps;
            std::this_thread::sleep_until(std::min(next, deadline));
        }
    } catch (...) {
        if (started) finish();
        if (started && !belongsTo(window, pid, process.get())) return;
        throw;
    }
    if (!started) throw std::runtime_error("No game window frame received.");
    finish();
}

bool decodedPicture(IMFSample* sample) {
    com_ptr<IMFMediaBuffer> buffer;
    check_hresult(sample->ConvertToContiguousBuffer(buffer.put()));
    // IMFMediaBuffer::Lock requests a packed view even for a padded 2D buffer.
    // Only inspect the exact NV12 layout requested from the decoder.
    BYTE* data = nullptr;
    DWORD length = 0;
    check_hresult(buffer->Lock(&data, nullptr, &length));
    const bool packed = data && length == bytes;
    // Older movies don't carry window bounds. Stay below the title bar.
    const bool picture = packed && hasPicture(data, width / 32, height / 4);
    check_hresult(buffer->Unlock());
    if (!packed) throw std::runtime_error("Unexpected decoded NV12 buffer size.");
    return picture;
}

struct Decoded {
    unsigned frames = 0;
    bool picture = false;
};

Decoded verify(const fs::path& file) {
    com_ptr<IMFSourceReader> reader;
    check_hresult(MFCreateSourceReaderFromURL(file.c_str(), nullptr, reader.put()));
    constexpr DWORD stream = static_cast<DWORD>(MF_SOURCE_READER_FIRST_VIDEO_STREAM);
    com_ptr<IMFMediaType> type;
    check_hresult(reader->GetNativeMediaType(stream, 0, type.put()));
    GUID codec{};
    UINT w, h;
    check_hresult(type->GetGUID(MF_MT_SUBTYPE, &codec));
    check_hresult(MFGetAttributeSize(type.get(), MF_MT_FRAME_SIZE, &w, &h));
    if (codec != MFVideoFormat_H264 || w != width || h != height)
        throw std::runtime_error("Expected 1280x720 H.264.");
    check_hresult(reader->SetCurrentMediaType(stream, nullptr, format(MFVideoFormat_NV12).get()));
    Decoded decoded;
    for (;;) {
        DWORD flags = 0;
        com_ptr<IMFSample> sample;
        check_hresult(reader->ReadSample(stream, 0, nullptr, &flags, nullptr, sample.put()));
        if (flags & MF_SOURCE_READERF_ERROR) throw std::runtime_error("Decoder error.");
        if (flags & MF_SOURCE_READERF_CURRENTMEDIATYPECHANGED) {
            com_ptr<IMFMediaType> current;
            check_hresult(reader->GetCurrentMediaType(stream, current.put()));
            check_hresult(current->GetGUID(MF_MT_SUBTYPE, &codec));
            check_hresult(MFGetAttributeSize(current.get(), MF_MT_FRAME_SIZE, &w, &h));
            if (codec != MFVideoFormat_NV12 || w != width || h != height)
                throw std::runtime_error("Unexpected decoded video format.");
        }
        if (sample) {
            ++decoded.frames;
            if (!decoded.picture) decoded.picture = decodedPicture(sample.get());
        }
        if (flags & MF_SOURCE_READERF_ENDOFSTREAM) break;
    }
    if (!decoded.frames) throw std::runtime_error("No decoded frames.");
    return decoded;
}

void selfTest(const fs::path& dir) {
    fs::create_directories(dir);
    auto file = dir / "game.mp4";
    Video video(file);
    Pixels source(640 * 480 * 4), pixels(bytes), framedBlack;
    Liveness live;
    for (UINT frame = 0; frame < 24; ++frame) {
        // Frames 6..17 stand for a window that delivers nothing: the video
        // repeats the last pixels, as the recording loop does.
        const bool fresh = frame < 6 || frame >= 18;
        const long long at = frame * 1000 / fps;
        if (fresh) {
            std::fill(source.begin(), source.end(), BYTE(frame * 10));
            if (frame == 20) {
                // Bright title and borders around a black client in a 4:3 window.
                for (UINT y = 32; y < 472; ++y)
                    std::fill_n(source.data() + (y * 640 + 8) * 4, 624 * 4, BYTE{0});
            } else if (frame >= 1 && frame <= 5) {
                // Static dark blue has nearly black luma but visible chroma.
                std::fill(source.begin(), source.end(), BYTE{0});
                for (size_t p = 0; p < source.size(); p += 4) source[p] = 12;
            }
            live.fresh(at, convert(source.data(), 640 * 4, 640, 480, pixels));
            if (frame == 20) framedBlack = pixels;
        }
        if (frame == 15) live.screenshot("stalled", at);
        if (frame == 20) live.screenshot("live", at);
        video.write(pixels);
        live.sample(at);
        if (frame == 15 && !preview(dir, source, 640, 480)) throw std::runtime_error("Failed to publish preview.");
    }
    video.finish();
    live.publish(dir);
    const auto mixed = verify(file);
    if (mixed.frames != 24 || !mixed.picture) throw std::runtime_error("Expected 24 decoded frames with content.");
    std::puts("OK: decoded 24 synthetic H.264 frames (1280x720, 12 fps).");
    const auto blackFile = dir / "black.mp4";
    Video blank(blackFile);
    blank.write(framedBlack);
    blank.write(framedBlack);
    blank.finish();
    const auto empty = verify(blackFile);
    if (empty.frames != 2 || empty.picture) throw std::runtime_error("Window decorations passed as game content.");
    // The video above has 24 samples whether or not the capture stalled. The
    // capture record must tell the two apart: here frames 6..17 repeat frame 5.
    std::ifstream in(dir / "capture.json", std::ios::binary);
    const std::string record{std::istreambuf_iterator<char>(in), std::istreambuf_iterator<char>()};
    const char* expected =
        "{\n  \"version\": 1,\n  \"samples\": 24,\n  \"fresh\": 12,\n  \"nonblack\": 10,\n  \"duration_ms\": 1916,\n"
        "  \"longest_gap_ms\": 1084,\n  \"longest_gap_at_ms\": 416,\n"
        "  \"screenshots\": [\n    {\"label\": \"stalled\", \"age_ms\": 834, \"black\": false},\n"
        "    {\"label\": \"live\", \"age_ms\": 0, \"black\": true}\n  ]\n}\n";
    if (record != expected) {
        std::fprintf(stderr, "capture.json:\n%s\n", record.c_str());
        throw std::runtime_error("Capture record does not show the stalled frames.");
    }
    // Reusing a screenshot label overwrites cleanly, and invalid request labels
    // are dropped without aborting recording.
    saveScreenshot(dir, "live");
    saveScreenshot(dir, "live");
    fs::remove(dir / "step-live.png");
    const auto req = dir / "screenshot.request";
    std::string pending;
    for (const char* bad : {"bad.label\r\n", "-\r\n", "   \r\n"}) {
        std::ofstream(req, std::ios::binary) << bad;
        if (pollScreenshotRequest(req, pending) || !pending.empty() || fs::exists(req))
            throw std::runtime_error("Invalid screenshot request was not discarded cleanly.");
    }
    std::ofstream(req, std::ios::binary) << "shot_ok\r\n";
    if (!pollScreenshotRequest(req, pending) || pending != "shot_ok" || fs::exists(req))
        throw std::runtime_error("Valid screenshot request was not accepted.");
    std::puts("OK: capture record separates 12 fresh frames from 12 repeated ones.");
}
}

int wmain(int argc, wchar_t** argv) {
    try {
        winrt::init_apartment(winrt::apartment_type::multi_threaded);
        check_hresult(MFStartup(MF_VERSION));
        int status = 0;
        try {
            if (argc == 3 && std::wstring_view(argv[1]) == L"--self-test") selfTest(fs::absolute(argv[2]));
            else if (argc == 3 && std::wstring_view(argv[1]) == L"--verify") {
                const auto decoded = verify(fs::absolute(argv[2]));
                std::printf("%u\n", decoded.frames);
                if (!decoded.picture) {
                    std::fprintf(stderr, "Recorder: all decoded frames are black in the sampled area.\n");
                    status = 3;
                }
            } else if (argc == 5) record(reinterpret_cast<HWND>(number(argv[1], UINTPTR_MAX)),
                DWORD(number(argv[2], MAXDWORD)), fs::absolute(argv[3]), UINT(number(argv[4], 86400)));
            else throw std::runtime_error("Use recorder.exe <hwnd> <pid> <out-dir> <seconds-max> or --self-test <out-dir>.");
        } catch (...) { MFShutdown(); throw; }
        check_hresult(MFShutdown());
        return status;
    } catch (const winrt::hresult_error& ex) {
        std::fwprintf(stderr, L"Recorder HRESULT 0x%08X: %ls\n", unsigned(ex.code().value), ex.message().c_str());
    } catch (const std::exception& ex) {
        std::fprintf(stderr, "Recorder: %s\n", ex.what());
    }
    return 1;
}
