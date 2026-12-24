/* Las traducciones de `host.m`, llamando a sus manejadores con sucesos hechos dentro del programa. No abre ventanas, no
 * coge el foco y no manda nada al sistema. `visor/host_test.sh` la compila y la corre. */
#define main host_main
#include "host.m"
#undef main

uint64_t teseo_visor_run(uint64_t argc, uint64_t argv, uint64_t host) {
    (void)argc;
    (void)argv;
    (void)host;
    return 0;
}

static int checks, failures;
#define CHECK(cond)                                                \
    do {                                                           \
        checks++;                                                  \
        if (!(cond)) {                                             \
            failures++;                                            \
            fprintf(stderr, "host_test.m:%d: %s\n", __LINE__, #cond); \
        }                                                          \
    } while (0)

static TvEvent last;
static char last_text[1024], last_character[64];

static int next(void) {
    memset(&last, 0, sizeof last);
    if (!host_next_event((uint64_t)(uintptr_t)&last, 0, 0)) return 0;
    snprintf(last_text, sizeof last_text, "%.*s", (int)last.text_len, last.text ? (const char *)last.text : "");
    snprintf(last_character, sizeof last_character, "%.*s", (int)last.character_len,
             last.character ? (const char *)last.character : "");
    return (int)last.kind;
}

static NSEvent *key(unsigned short code, NSString *chars, NSString *bare, NSEventModifierFlags flags) {
    return [NSEvent keyEventWithType:NSEventTypeKeyDown
                            location:NSZeroPoint
                       modifierFlags:flags
                           timestamp:0
                        windowNumber:0
                             context:nil
                          characters:chars
         charactersIgnoringModifiers:bare
                           isARepeat:NO
                             keyCode:code];
}

@interface FakePinch : NSObject
@property(nonatomic) double magnification;
@end
@implementation FakePinch
@end

@interface FakeDrag : NSObject
@property(nonatomic, strong) NSPasteboard *draggingPasteboard;
@end
@implementation FakeDrag
@end

static void keys(void) {
    struct {
        unsigned short code;
        unichar ch;
        uint64_t expect;
        const char *text;
    } named[] = {
        {53, 0x1B, KEY_ESCAPE, "\x1b"},     {36, '\r', KEY_ENTER, "\r"},          {76, 3, KEY_ENTER, "\x03"},
        {51, 0x7F, KEY_BACKSPACE, "\x7f"},  {125, 0xF701, KEY_DOWN, ""},          {126, 0xF700, KEY_UP, ""},
        {123, 0xF702, KEY_LEFT, ""},        {124, 0xF703, KEY_RIGHT, ""},         {121, 0xF72D, KEY_PAGE_DOWN, ""},
        {116, 0xF72C, KEY_PAGE_UP, ""},     {49, ' ', KEY_SPACE, " "},            {115, 0xF729, KEY_HOME, ""},
        {119, 0xF72B, KEY_END, ""},         {122, 0xF704, KEY_OTHER, ""},         {48, '\t', KEY_OTHER, "\t"},
    };
    for (size_t i = 0; i < sizeof named / sizeof *named; i++) {
        NSString *s = [NSString stringWithCharacters:&named[i].ch length:1];
        [view keyDown:key(named[i].code, s, s, 0)];
        CHECK(next() == EV_KEY && last.key == named[i].expect);
        CHECK(!strcmp(last_text, named[i].text));
    }
    [view keyDown:key(3, @"f", @"f", NSEventModifierFlagCommand)];
    CHECK(next() == EV_KEY && last.key == KEY_CHARACTER && last.modifiers == 8);
    CHECK(!strcmp(last_character, "f") && !strcmp(last_text, "f"));
    [view keyDown:key(14, @"é", @"e", NSEventModifierFlagShift | NSEventModifierFlagOption)];
    CHECK(next() == EV_KEY && last.modifiers == 5 && !strcmp(last_text, "é") && !strcmp(last_character, "e"));
    /* Una tecla muerta no escribe nada todavía. */
    [view keyDown:key(39, @"", @"", 0)];
    CHECK(next() == EV_KEY && last.key == KEY_OTHER && last.text_len == 0);
    [view flagsChanged:key(0, @"", @"", NSEventModifierFlagControl)];
    CHECK(next() == EV_MODIFIERS && last.modifiers == 2);
    CHECK(next() == 0);
}

static NSEvent *scroll(CGScrollEventUnit unit, int dy, int dx) {
    CGEventRef raw = CGEventCreateScrollWheelEvent(NULL, unit, 2, dy, dx);
    NSEvent *event = [NSEvent eventWithCGEvent:raw];
    CFRelease(raw);
    return event;
}

static void pointer(void) {
    NSEvent *pixels = scroll(kCGScrollEventUnitPixel, -30, 7);
    [view scrollWheel:pixels];
    CHECK(next() == EV_WHEEL && last.key == 0);
    CHECK(last.a == pixels.scrollingDeltaX && last.b == pixels.scrollingDeltaY && last.b < 0 && last.a > 0);
    [view scrollWheel:scroll(kCGScrollEventUnitLine, 3, 0)];
    CHECK(next() == EV_WHEEL && last.key == 1 && last.b > 0);
    FakePinch *pinch = [FakePinch new];
    pinch.magnification = 0.25;
    [view magnifyWithEvent:(NSEvent *)pinch];
    CHECK(next() == EV_PINCH && last.a == 0.25);
    /* Con una ventana que no se enseña, para que las coordenadas tengan de dónde salir. */
    NSWindow *hidden = [[NSWindow alloc] initWithContentRect:NSMakeRect(0, 0, 100, 80)
                                                   styleMask:NSWindowStyleMaskBorderless
                                                     backing:NSBackingStoreBuffered
                                                       defer:YES];
    hidden.releasedWhenClosed = NO;
    TvView *inside = [[TvView alloc] initWithFrame:NSMakeRect(0, 0, 100, 80)];
    hidden.contentView = inside;
    while (next()) {
    }
    NSEvent *move = [NSEvent mouseEventWithType:NSEventTypeMouseMoved
                                       location:NSMakePoint(10, 70)
                                  modifierFlags:0
                                      timestamp:0
                                   windowNumber:0
                                        context:nil
                                    eventNumber:0
                                     clickCount:0
                                       pressure:0];
    [inside mouseMoved:move];
    /* Arriba a la izquierda, como `winit`. */
    CHECK(next() == EV_CURSOR && last.a == 10 && last.b == 10);
    [inside setFrameSize:NSMakeSize(120, 90)];
    CHECK(next() == EV_RESIZE && last.c == hidden.backingScaleFactor);
    CHECK(last.a == 120 * last.c && last.b == 90 * last.c);
    [hidden close];
}

static void files(void) {
    NSPasteboard *board = [NSPasteboard pasteboardWithUniqueName];
    [board writeObjects:@[ [NSURL fileURLWithPath:@"/tmp/un archivo ñ.pdf"] ]];
    FakeDrag *drag = [FakeDrag new];
    drag.draggingPasteboard = board;
    CHECK([view draggingEntered:(id<NSDraggingInfo>)drag] == NSDragOperationCopy);
    CHECK([view performDragOperation:(id<NSDraggingInfo>)drag]);
    CHECK(next() == EV_DROP);
    CHECK(!strcmp(last_text, @"/tmp/un archivo ñ.pdf".precomposedStringWithCanonicalMapping.UTF8String) ||
          !strcmp(last_text, @"/tmp/un archivo ñ.pdf".decomposedStringWithCanonicalMapping.UTF8String));
    [board releaseGlobally];
}

static void closing(void) {
    TvDelegate *delegate = [TvDelegate new];
    CHECK([delegate windowShouldClose:window] == NO);
    CHECK(next() == EV_CLOSE);
    CHECK([delegate applicationShouldTerminate:NSApp] == NSTerminateCancel);
    CHECK(next() == EV_CLOSE);
    build_menu();
    NSMenu *menu = [NSApp.mainMenu itemAtIndex:0].submenu;
    CHECK([menu itemAtIndex:menu.numberOfItems - 1].action == @selector(terminate:));
    host_wake(0, 0, 0);
    host_wake(0, 0, 0);
    CHECK(next() == EV_WAKE);
    CHECK(next() == 0);
    host_wake(0, 0, 0);
    CHECK(next() == EV_WAKE);
}

/* Lo que entrega Blood se ve del derecho y con sus colores. */
static void picture(void) {
    uint32_t pixels[4 * 2] = {0x00ff0000, 0x00ff0000, 0x0000ff00, 0x0000ff00, 0x000000ff, 0x000000ff, 0x00ffffff, 0x00ffffff};
    TvView *canvas = [[TvView alloc] initWithFrame:NSMakeRect(0, 0, 4, 2)];
    view = canvas;
    host_present((uint64_t)(uintptr_t)pixels, 4, 2);
    memset(pixels, 0, sizeof pixels); /* `present` copia. */
    for (int i = 0; i < 20 && !canvas.image; i++) CFRunLoopRunInMode(kCFRunLoopDefaultMode, 0.01, true);
    CHECK(canvas.image != NULL);
    NSBitmapImageRep *shot = [[NSBitmapImageRep alloc] initWithBitmapDataPlanes:NULL
                                                                     pixelsWide:4
                                                                     pixelsHigh:2
                                                                  bitsPerSample:8
                                                                samplesPerPixel:4
                                                                       hasAlpha:YES
                                                                       isPlanar:NO
                                                                 colorSpaceName:NSDeviceRGBColorSpace
                                                                    bytesPerRow:16
                                                                   bitsPerPixel:32];
    [canvas cacheDisplayInRect:canvas.bounds toBitmapImageRep:shot];
    const uint8_t *d = shot.bitmapData;
    CHECK(d[0] > 200 && d[1] < 60 && d[2] < 60);          /* arriba izquierda: rojo */
    CHECK(d[12] < 60 && d[13] > 200 && d[14] < 60);       /* arriba derecha: verde */
    CHECK(d[16] < 60 && d[17] < 60 && d[18] > 200);       /* abajo izquierda: azul */
    CHECK(d[28] > 200 && d[29] > 200 && d[30] > 200);     /* abajo derecha: blanco */
}

int main(void) {
    @autoreleasepool {
        [NSApplication sharedApplication];
        NSApp.activationPolicy = NSApplicationActivationPolicyProhibited;
        view = [[TvView alloc] initWithFrame:NSMakeRect(0, 0, 100, 80)];
        keys();
        pointer();
        files();
        closing();
        picture();
    }
    printf("host_test: %d comprobaciones, %d fallos\n", checks, failures);
    return failures != 0;
}
