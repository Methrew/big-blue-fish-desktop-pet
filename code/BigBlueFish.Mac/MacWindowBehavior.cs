// Fork-original file of the Taiwan Traditional Chinese edition by Methrew (2026-11-15); not part of upstream Bai-Cute/big-blue-fish-desktop-pet.
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;

namespace BigBlueFish.Windows;

// AppKit window behaviour of the pet through objc_msgSend, like the rest of CompanionNative (no native library of our own).
// Everything here runs on the UI (AppKit main) thread.
internal static partial class CompanionNative
{
    // ---- Click-through between frames ----
    // The alpha plane of the last presented frame, re-evaluated by the 40 ms tick as well, so click-through still follows
    // the pointer while frames stop (a clip switch, a failed decoder). Before the first frame the window passes clicks
    // through, so a cold start never leaves an invisible rectangle that blocks clicks.
    static byte[] shapeAlpha = [];
    static int shapeWidth, shapeHeight;
    static bool shapeMirrored;
    static IntPtr shapeWindow;

    static IntPtr WindowOf(IntPtr handle) => handle == IntPtr.Zero ? IntPtr.Zero
        : SendBool(handle, "respondsToSelector:", Selector("setIgnoresMouseEvents:")) ? handle : Send(handle, "window");

    // Every pixel of a 640x360 frame; every other pixel of every other row of a 1280x720 one (the hardware-decoded clips,
    // 60 frames a second), which still tells the fish from the space around her and keeps the copy at 230,400 bytes.
    static void KeepShape(IntPtr handle, byte[] pixels, int width, int height, bool mirror)
    {
        int step = width * height > 640 * 360 ? 2 : 1, w = width / step, h = height / step;
        if (shapeAlpha.Length != w * h) shapeAlpha = new byte[w * h];
        for (int y = 0; y < h; y++)
        {
            int row = y * step * width, target = y * w;
            for (int x = 0; x < w; x++) shapeAlpha[target + x] = pixels[(row + x * step) * 4 + 3];
        }
        shapeWidth = w; shapeHeight = h; shapeMirrored = mirror;
        if (shapeWindow == IntPtr.Zero) shapeWindow = WindowOf(handle);
    }

    // The pet window as soon as it is shown: clicks pass through it until a frame gives it a shape.
    internal static void TrackPointerWindow(IntPtr handle)
    {
        var window = WindowOf(handle); if (window == IntPtr.Zero) return;
        shapeWindow = window; UpdatePointerPassThrough();
    }

    // While a mouse button is held: whether the press went to some other window (a file dragged from Finder, a selection in
    // another app, a window over the fish such as the Dock or a screenshot thumbnail); null while no button is held. Decided
    // once, at the first look after the press, by the window a mouse-down at the pointer hits: the pet's own window only
    // while it took clicks there. A press on the fish keeps the pointer over her window, which follows it while she is dragged.
    static bool? pressedElsewhere;

    internal static void UpdatePointerPassThrough()
    {
        var window = shapeWindow;
        if (window == IntPtr.Zero) return;
        // The pet's own press or drag (petting or moving the fish) is never dropped. A press that began elsewhere keeps its
        // events in the window it began in, so the shape still decides: a file dragged from Finder over the fish finds the
        // window and can be dropped on her, and it passes on to what is behind her transparent pixels.
        if (Send(Class("NSEvent"), "pressedMouseButtons") == IntPtr.Zero) pressedElsewhere = null;
        else if (!(pressedElsewhere ??= objc_msgSend_number_at(Class("NSWindow"), Selector("windowNumberAtPoint:belowWindowWithWindowNumber:"),
            SendPoint(Class("NSEvent"), "mouseLocation"), 0) != objc_msgSend_nint(window, Selector("windowNumber")))) return;
        bool opaque = false;
        if (shapeWidth > 0)
        {
            var mouse = SendPoint(Class("NSEvent"), "mouseLocation"); var frame = SendRect(window, "frame");
            if (frame.Width <= 0 || frame.Height <= 0) return;
            int x = (int)Math.Floor((mouse.X - frame.X) * shapeWidth / frame.Width), y = (int)Math.Floor((frame.Y + frame.Height - mouse.Y) * shapeHeight / frame.Height);
            if (shapeMirrored) x = shapeWidth - 1 - x;
            opaque = x >= 0 && y >= 0 && x < shapeWidth && y < shapeHeight && shapeAlpha[y * shapeWidth + x] >= 8;
        }
        // Only a change is sent to AppKit (Avalonia never sets ignoresMouseEvents on a window itself).
        if (objc_msgSend_getbool(window, Selector("ignoresMouseEvents")) != !opaque) SendBool(window, "setIgnoresMouseEvents:", !opaque);
    }

    // ---- Spaces ----
    const nuint CanJoinAllSpaces = 1 << 0, Stationary = 1 << 4, IgnoresCycle = 1 << 6, FullScreenAuxiliary = 1 << 8;
    // The groups those bits belong to, each holding mutually exclusive options (AppKit raises an exception for a
    // conflicting pair): Spaces (CanJoinAllSpaces, MoveToActiveSpace), Exposé (Managed, Transient, Stationary),
    // window cycling (ParticipatesInCycle, IgnoresCycle) and full screen (Primary, Auxiliary, None).
    const nuint SpacesGroups = 0b11_1111_1111;
    // The behaviour Avalonia gave each window before it was changed here, to put back when the setting is turned off.
    static readonly ConditionalWeakTable<Avalonia.Controls.TopLevel, StrongBox<nuint>> originalBehaviour = new();

    // On every Space, left alone by Mission Control and out of the window cycle; over full-screen apps only when the
    // pet is not hidden there anyway. Avalonia resets the behaviour of owned windows when it shows them again, so this is
    // applied again on every Opened.
    internal static void ConfigureSpaces(Avalonia.Controls.TopLevel topLevel, bool allSpaces, bool overFullScreen)
    {
        var window = WindowOf(topLevel.TryGetPlatformHandle()?.Handle ?? IntPtr.Zero);
        if (window == IntPtr.Zero || !SendBool(window, "respondsToSelector:", Selector("setCollectionBehavior:"))) return;
        nuint current = objc_msgSend_nuint(window, Selector("collectionBehavior"));
        nuint wanted;
        if (allSpaces)
        {
            originalBehaviour.GetValue(topLevel, _ => new StrongBox<nuint>(current));
            wanted = (current & ~SpacesGroups) | CanJoinAllSpaces | Stationary | IgnoresCycle | (overFullScreen ? FullScreenAuxiliary : 0);
        }
        else if (originalBehaviour.TryGetValue(topLevel, out var original)) { wanted = original.Value; originalBehaviour.Remove(topLevel); }
        else return; // never changed here: Avalonia's own behaviour stays
        if (wanted != current) objc_msgSend_set_nuint(window, Selector("setCollectionBehavior:"), wanted);
    }

    // ---- Keyboard focus after a click or drag ----
    // A click on any window of an inactive app activates the app (Avalonia has no non-activating panel), so petting or
    // dragging the fish would take the keyboard from the app the user is typing in; Windows avoids this with
    // WS_EX_NOACTIVATE. The tick remembers the last other frontmost app and whether this app was active; a press keeps
    // that pid only when this app was not active, and the release hands activation back to it.
    static int lastOtherPid, rememberedPid;
    static bool activeAtLastTick;

    internal static void TrackActivation()
    {
        int pid = FrontmostPid();
        if (pid != 0 && pid != Environment.ProcessId) lastOtherPid = pid;
        activeAtLastTick = objc_msgSend_getbool(Send(Class("NSRunningApplication"), "currentApplication"), Selector("isActive"));
    }
    internal static void RememberFrontmost() => rememberedPid = activeAtLastTick ? 0 : lastOtherPid;
    internal static void ForgetFrontmost() => rememberedPid = 0;
    internal static void RestoreFrontmost()
    {
        int pid = rememberedPid; rememberedPid = 0;
        if (pid == 0 || pid == Environment.ProcessId) return;
        var current = Send(Class("NSRunningApplication"), "currentApplication");
        if (!objc_msgSend_getbool(current, Selector("isActive"))) return; // the user has already moved on
        var application = objc_msgSend_pid(Class("NSRunningApplication"), Selector("runningApplicationWithProcessIdentifier:"), pid);
        if (application == IntPtr.Zero || objc_msgSend_getbool(application, Selector("isTerminated"))) return;
        // Cooperative activation (macOS 14, the minimum this app supports): yield, then let that app activate itself.
        var shared = Send(Class("NSApplication"), "sharedApplication");
        if (!SendBool(shared, "respondsToSelector:", Selector("yieldActivationToApplication:"))
            || !SendBool(application, "respondsToSelector:", Selector("activateFromApplication:options:"))) return;
        objc_msgSend_ptr(shared, Selector("yieldActivationToApplication:"), application);
        objc_msgSend_activate(application, Selector("activateFromApplication:options:"), current, 0);
    }

    // ---- Drawing surface ----
    // With Metal (繪圖方式 Metal, or where OpenGL cannot start; Program.RenderingModes puts OpenGL first since 1.1.5-tw.3),
    // Avalonia.Native (12.1.4) draws a window into a CAMetalLayer whose drawableSize is set to the view's pixel size only
    // when a frame is drawn on the main thread (AvnMetalRenderTarget.BeginDrawing); frames its render thread draws after a
    // resize keep the earlier size, and the layer (contentsGravity resize) shows that surface stretched over the window
    // until AppKit draws one on the main thread. The handle is the AvnWindow; its AvnView, a subview of the content view,
    // hosts the layer. The layer and both sizes in pixels; null when the window draws some other way.
    internal static (IntPtr Layer, CGPoint Drawable, int Width, int Height)? Surface(Avalonia.Controls.TopLevel topLevel)
    {
        IntPtr window = WindowOf(topLevel.TryGetPlatformHandle()?.Handle ?? IntPtr.Zero), content = Send(window, "contentView");
        if (content == IntPtr.Zero) return null;
        IntPtr subviews = Send(content, "subviews"); long count = subviews == IntPtr.Zero ? 0 : (long)Send(subviews, "count");
        for (long i = 0; i <= count; i++)
        {
            IntPtr view = i == count ? content : objc_msgSend_index(subviews, Selector("objectAtIndex:"), (nuint)i), layer = Send(view, "layer");
            if (layer == IntPtr.Zero || !SendBool(layer, "respondsToSelector:", Selector("drawableSize"))) continue;
            var bounds = SendRect(view, "bounds"); double scale = objc_msgSend_double(window, Selector("backingScaleFactor"));
            // AvnView sizes the surface as (int)convertSizeToBacking(frame.size).
            return (layer, SendPoint(layer, "drawableSize"), (int)(bounds.Width * scale), (int)(bounds.Height * scale));
        }
        return null;
    }

    // --test-mode only: with OpenGL (and software drawing) AvnView's layer is a plain CALayer whose contents are the
    // IOSurface of the last frame shown (Avalonia.Native's IOSurfaceRenderTarget); its size and the view's, in pixels, as
    // Surface gives them for Metal. Null when the layer holds no IOSurface.
    internal static (CGPoint Contents, int Width, int Height)? ContentsSurface(Avalonia.Controls.TopLevel topLevel)
    {
        IntPtr window = WindowOf(topLevel.TryGetPlatformHandle()?.Handle ?? IntPtr.Zero), content = Send(window, "contentView"), surfaceClass = Class("IOSurface");
        if (content == IntPtr.Zero || surfaceClass == IntPtr.Zero) return null;
        IntPtr subviews = Send(content, "subviews"); long count = subviews == IntPtr.Zero ? 0 : (long)Send(subviews, "count");
        for (long i = 0; i <= count; i++)
        {
            IntPtr view = i == count ? content : objc_msgSend_index(subviews, Selector("objectAtIndex:"), (nuint)i), layer = Send(view, "layer");
            IntPtr contents = layer == IntPtr.Zero ? IntPtr.Zero : Send(layer, "contents");
            if (contents == IntPtr.Zero || !SendBool(contents, "isKindOfClass:", surfaceClass)) continue;
            var bounds = SendRect(view, "bounds"); double scale = objc_msgSend_double(window, Selector("backingScaleFactor"));
            return (new CGPoint { X = objc_msgSend_nint(contents, Selector("width")), Y = objc_msgSend_nint(contents, Selector("height")) },
                (int)(bounds.Width * scale), (int)(bounds.Height * scale));
        }
        return null;
    }

    // How Avalonia actually draws the window, for the log (Program.Rendering asks; Avalonia may fall back). First the
    // graphics backend Avalonia registered (internal API, read by reflection: MetalPlatformGraphics, or
    // AvaloniaNativeGlPlatformGraphics, or none for the software framebuffer), as with OpenGL and with software rendering
    // the window's layer is a plain CALayer either way (seen 2026-11-30; Avalonia.Native draws OpenGL into an IOSurface,
    // not a CAOpenGLLayer). If that cannot be read, the layer: "metal" for a CAMetalLayer, else "other" (OpenGL or
    // software, which the layer cannot tell apart).
    internal static string SurfaceKind(Avalonia.Controls.TopLevel topLevel)
    {
        try
        {
            var avalonia = typeof(Avalonia.AvaloniaObject).Assembly;
            const System.Reflection.BindingFlags anyStatic = System.Reflection.BindingFlags.Public | System.Reflection.BindingFlags.NonPublic | System.Reflection.BindingFlags.Static;
            object? locator = avalonia.GetType("Avalonia.AvaloniaLocator")?.GetProperty("Current", anyStatic)?.GetValue(null);
            if (locator != null && avalonia.GetType("Avalonia.Platform.IPlatformGraphics") is { } graphicsType
                && locator.GetType().GetMethod("GetService", [typeof(Type)]) is { } getService)
            {
                string? name = getService.Invoke(locator, [graphicsType])?.GetType().Name;
                return name == null ? "software" : name.Contains("Metal", StringComparison.Ordinal) ? "metal" : name.Contains("Gl", StringComparison.Ordinal) ? "opengl" : "other";
            }
        }
        catch (Exception error) when (error is System.Reflection.TargetInvocationException or MemberAccessException or InvalidOperationException) { }
        IntPtr window = WindowOf(topLevel.TryGetPlatformHandle()?.Handle ?? IntPtr.Zero), content = Send(window, "contentView");
        if (content == IntPtr.Zero) return "other";
        IntPtr subviews = Send(content, "subviews"); long count = subviews == IntPtr.Zero ? 0 : (long)Send(subviews, "count");
        IntPtr metal = Class("CAMetalLayer");
        for (long i = 0; i <= count; i++)
        {
            IntPtr view = i == count ? content : objc_msgSend_index(subviews, Selector("objectAtIndex:"), (nuint)i), layer = Send(view, "layer");
            if (layer != IntPtr.Zero && metal != IntPtr.Zero && SendBool(layer, "isKindOfClass:", metal)) return "metal";
        }
        return "other";
    }

    // --test-mode only (test-status.json): the classes of the layers SurfaceKind looks at, and of their sublayers.
    internal static string SurfaceClasses(Avalonia.Controls.TopLevel topLevel)
    {
        IntPtr window = WindowOf(topLevel.TryGetPlatformHandle()?.Handle ?? IntPtr.Zero), content = Send(window, "contentView");
        if (content == IntPtr.Zero) return "";
        var names = new List<string>();
        void Add(IntPtr layer, int depth)
        {
            if (layer == IntPtr.Zero || depth > 3) return;
            names.Add(new string('>', depth) + Marshal.PtrToStringUTF8(object_getClassName(layer)));
            IntPtr sublayers = Send(layer, "sublayers"); long n = sublayers == IntPtr.Zero ? 0 : (long)Send(sublayers, "count");
            for (long j = 0; j < n; j++) Add(objc_msgSend_index(sublayers, Selector("objectAtIndex:"), (nuint)j), depth + 1);
        }
        IntPtr subviews = Send(content, "subviews"); long count = subviews == IntPtr.Zero ? 0 : (long)Send(subviews, "count");
        for (long i = 0; i <= count; i++)
        {
            IntPtr view = i == count ? content : objc_msgSend_index(subviews, Selector("objectAtIndex:"), (nuint)i);
            names.Add(Marshal.PtrToStringUTF8(object_getClassName(view)) ?? "?"); Add(Send(view, "layer"), 1);
        }
        return string.Join(",", names);
    }
    [DllImport(Objc)] static extern IntPtr object_getClassName(IntPtr instance);

    // Whether the window's surface had a size other than the window's; then its layer is marked for display, so AppKit
    // draws the next frame on the main thread, which gives the surface the window's size.
    internal static bool RefreshStaleSurface(Avalonia.Controls.TopLevel topLevel)
    {
        if (Surface(topLevel) is not { } surface || Math.Abs(surface.Drawable.X - surface.Width) <= 1 && Math.Abs(surface.Drawable.Y - surface.Height) <= 1) return false;
        objc_msgSend(surface.Layer, Selector("setNeedsDisplay"));
        return true;
    }

    // --test-mode only: gives the window's surface `factor` times its height, as a frame drawn off the main thread after a
    // resize leaves it: half after the window grew (its lower part cut off), more after it shrank (everything squeezed).
    internal static bool ResizeSurfaceForTest(Avalonia.Controls.TopLevel topLevel, double factor)
    {
        if (Surface(topLevel) is not { } surface) return false;
        objc_msgSend_size(surface.Layer, Selector("setDrawableSize:"), new CGPoint { X = surface.Drawable.X, Y = Math.Max(1, Math.Floor(surface.Drawable.Y * factor)) });
        return true;
    }

    [DllImport(Objc, EntryPoint = "objc_msgSend")] static extern double objc_msgSend_double(IntPtr target, IntPtr selector);
    [DllImport(Objc, EntryPoint = "objc_msgSend")] static extern IntPtr objc_msgSend_index(IntPtr target, IntPtr selector, nuint index);
    [DllImport(Objc, EntryPoint = "objc_msgSend")] static extern void objc_msgSend_size(IntPtr target, IntPtr selector, CGPoint size); // a CGSize: two doubles, as CGPoint
    [DllImport(Objc, EntryPoint = "objc_msgSend")] [return: MarshalAs(UnmanagedType.I1)] static extern bool objc_msgSend_getbool(IntPtr target, IntPtr selector);
    [DllImport(Objc, EntryPoint = "objc_msgSend")] static extern nuint objc_msgSend_nuint(IntPtr target, IntPtr selector);
    [DllImport(Objc, EntryPoint = "objc_msgSend")] static extern nint objc_msgSend_nint(IntPtr target, IntPtr selector);
    [DllImport(Objc, EntryPoint = "objc_msgSend")] static extern nint objc_msgSend_number_at(IntPtr target, IntPtr selector, CGPoint point, nint below);
    [DllImport(Objc, EntryPoint = "objc_msgSend")] static extern void objc_msgSend_set_nuint(IntPtr target, IntPtr selector, nuint value);
    [DllImport(Objc, EntryPoint = "objc_msgSend")] static extern IntPtr objc_msgSend_pid(IntPtr target, IntPtr selector, int pid);
    [DllImport(Objc, EntryPoint = "objc_msgSend")] static extern void objc_msgSend_ptr(IntPtr target, IntPtr selector, IntPtr argument);
    [DllImport(Objc, EntryPoint = "objc_msgSend")] [return: MarshalAs(UnmanagedType.I1)] static extern bool objc_msgSend_activate(IntPtr target, IntPtr selector, IntPtr application, nuint options);
}
