/* La ventana de `teseo-visor` en macOS. Rust usa `winit`, `softbuffer` y `rfd`; aquí AppKit, y solo para traducir:
 * abrir la ventana, pasar teclas, rueda, pellizco, ratón, tamaño, escala y archivos soltados, enseñar el diálogo de
 * abrir y copiar los píxeles. Qué hace cada cosa lo decide Blood (`app.blood`).
 *
 * AppKit manda en el hilo principal y se limita a poner cada evento en una cola. El visor corre su bucle en otro hilo,
 * que saca de la cola, compone y entrega los píxeles: así sigue dibujando mientras AppKit está metido en su propio bucle
 * (al estirar la ventana o con un menú abierto). */
#import <Cocoa/Cocoa.h>
#include <pthread.h>
#include <signal.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#include "paginas.h"

uint64_t teseo_visor_run(uint64_t argc, uint64_t argv, uint64_t host);

/* Los mismos números que `key_of` y `App.take`. */
enum { EV_RESIZE = 1, EV_KEY, EV_MODIFIERS, EV_WHEEL, EV_CURSOR, EV_PINCH, EV_DROP, EV_CLOSE, EV_REDRAW, EV_WAKE };
enum {
    KEY_ESCAPE = 1, KEY_ENTER, KEY_BACKSPACE, KEY_DOWN, KEY_UP, KEY_LEFT, KEY_RIGHT, KEY_PAGE_DOWN, KEY_PAGE_UP,
    KEY_SPACE, KEY_HOME, KEY_END, KEY_CHARACTER, KEY_OTHER
};

/* `RawEvent`: diez palabras de 64 bits. */
typedef struct {
    uint64_t kind, key, modifiers;
    double a, b, c;
    const uint8_t *text;
    uint64_t text_len;
    const uint8_t *character;
    uint64_t character_len;
} TvEvent;

typedef struct Node {
    TvEvent event;
    struct Node *next;
} Node;

static pthread_mutex_t queue_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t queue_signal = PTHREAD_COND_INITIALIZER;
static Node *queue_head, *queue_tail;
static int wake_pending;
/* El texto del último evento entregado, que vive hasta pedir el siguiente. */
static uint8_t *held_text, *held_character;

static uint8_t *copy_bytes(const void *bytes, size_t len) {
    if (len == 0) return NULL;
    uint8_t *out = malloc(len);
    if (out) memcpy(out, bytes, len);
    return out;
}

static void push_event(TvEvent e, NSString *text, NSString *character) {
    Node *node = calloc(1, sizeof(Node));
    if (!node) return;
    const char *t = text.UTF8String;
    const char *c = character.UTF8String;
    e.text_len = t ? strlen(t) : 0;
    e.text = copy_bytes(t, e.text_len);
    e.character_len = c ? strlen(c) : 0;
    e.character = copy_bytes(c, e.character_len);
    node->event = e;
    pthread_mutex_lock(&queue_lock);
    if (queue_tail) queue_tail->next = node;
    else queue_head = node;
    queue_tail = node;
    pthread_cond_signal(&queue_signal);
    pthread_mutex_unlock(&queue_lock);
}

static void push_plain(uint64_t kind, double a, double b, double c) {
    TvEvent e = {0};
    e.kind = kind;
    e.a = a;
    e.b = b;
    e.c = c;
    push_event(e, nil, nil);
}

/* Lo llaman los hilos de Blood (`Wake`): basta un aviso pendiente. */
static uint64_t host_wake(uint64_t ctx, uint64_t unused_a, uint64_t unused_b) {
    (void)ctx;
    (void)unused_a;
    (void)unused_b;
    pthread_mutex_lock(&queue_lock);
    int already = wake_pending;
    wake_pending = 1;
    pthread_mutex_unlock(&queue_lock);
    if (!already) push_plain(EV_WAKE, 0, 0, 0);
    return 0;
}

static uint64_t host_next_event(uint64_t out, uint64_t wait, uint64_t unused) {
    (void)unused;
    free(held_text);
    free(held_character);
    held_text = held_character = NULL;
    pthread_mutex_lock(&queue_lock);
    while (!queue_head && wait) pthread_cond_wait(&queue_signal, &queue_lock);
    Node *node = queue_head;
    if (node) {
        queue_head = node->next;
        if (!queue_head) queue_tail = NULL;
        if (node->event.kind == EV_WAKE) wake_pending = 0;
    }
    pthread_mutex_unlock(&queue_lock);
    if (!node) return 0;
    held_text = (uint8_t *)node->event.text;
    held_character = (uint8_t *)node->event.character;
    memcpy((void *)(uintptr_t)out, &node->event, sizeof(TvEvent));
    free(node);
    return 1;
}

@interface TvView : NSView
@property(nonatomic) CGImageRef image;
@end

static NSWindow *window;
static TvView *view;

static uint64_t modifiers_of(NSEventModifierFlags flags) {
    uint64_t m = 0;
    if (flags & NSEventModifierFlagShift) m |= 1;
    if (flags & NSEventModifierFlagControl) m |= 2;
    if (flags & NSEventModifierFlagOption) m |= 4;
    if (flags & NSEventModifierFlagCommand) m |= 8;
    return m;
}

@implementation TvView
- (BOOL)isFlipped { return YES; }
- (BOOL)isOpaque { return YES; }
- (BOOL)acceptsFirstResponder { return YES; }
- (BOOL)acceptsFirstMouse:(NSEvent *)event { return YES; }

- (void)reportSize {
    NSRect pixels = [self convertRectToBacking:self.bounds];
    double scale = self.window ? self.window.backingScaleFactor : 1.0;
    push_plain(EV_RESIZE, round(pixels.size.width), round(pixels.size.height), scale);
}
- (void)setFrameSize:(NSSize)size {
    [super setFrameSize:size];
    if (self.window) [self reportSize];
}
- (void)viewDidChangeBackingProperties {
    [super viewDidChangeBackingProperties];
    if (self.window) [self reportSize];
}
- (void)drawRect:(NSRect)dirty {
    if (!self.image) return;
    CGContextRef context = NSGraphicsContext.currentContext.CGContext;
    double scale = self.window ? self.window.backingScaleFactor : 1.0;
    double w = CGImageGetWidth(self.image) / scale, h = CGImageGetHeight(self.image) / scale;
    CGContextSaveGState(context);
    CGContextSetInterpolationQuality(context, kCGInterpolationNone);
    CGContextTranslateCTM(context, 0, h);
    CGContextScaleCTM(context, 1, -1);
    CGContextDrawImage(context, CGRectMake(0, 0, w, h), self.image);
    CGContextRestoreGState(context);
}

/* Las teclas con nombre, por su código físico; las demás, con el carácter que dan sin Control (la tecla lógica de
 * `winit`) y lo que escriben. */
- (void)keyDown:(NSEvent *)event {
    TvEvent e = {0};
    e.kind = EV_KEY;
    e.modifiers = modifiers_of(event.modifierFlags);
    NSString *text = event.characters;
    NSString *character = event.charactersIgnoringModifiers;
    switch (event.keyCode) {
    case 53: e.key = KEY_ESCAPE; break;
    case 36: case 76: e.key = KEY_ENTER; break;
    case 51: e.key = KEY_BACKSPACE; break;
    case 125: e.key = KEY_DOWN; break;
    case 126: e.key = KEY_UP; break;
    case 123: e.key = KEY_LEFT; break;
    case 124: e.key = KEY_RIGHT; break;
    case 121: e.key = KEY_PAGE_DOWN; break;
    case 116: e.key = KEY_PAGE_UP; break;
    case 49: e.key = KEY_SPACE; break;
    case 115: e.key = KEY_HOME; break;
    case 119: e.key = KEY_END; break;
    default: e.key = KEY_CHARACTER; break;
    }
    /* Las teclas de función son caracteres de uso privado: no escriben nada. */
    if (character.length == 0) {
        if (e.key == KEY_CHARACTER) e.key = KEY_OTHER;
    } else if (e.key == KEY_CHARACTER) {
        unichar first = [character characterAtIndex:0];
        if (first >= 0xF700 && first <= 0xF8FF) e.key = KEY_OTHER;
        else if (first < 0x20 || first == 0x7F) e.key = KEY_OTHER;
    }
    if (text.length > 0) {
        unichar first = [text characterAtIndex:0];
        if (first >= 0xF700 && first <= 0xF8FF) text = @"";
    }
    push_event(e, text, character);
}
- (void)flagsChanged:(NSEvent *)event {
    TvEvent e = {0};
    e.kind = EV_MODIFIERS;
    e.modifiers = modifiers_of(event.modifierFlags);
    push_event(e, nil, nil);
}
- (void)scrollWheel:(NSEvent *)event {
    TvEvent e = {0};
    e.kind = EV_WHEEL;
    e.modifiers = modifiers_of(event.modifierFlags);
    e.key = event.hasPreciseScrollingDeltas ? 0 : 1;
    e.a = event.scrollingDeltaX;
    e.b = event.scrollingDeltaY;
    push_event(e, nil, nil);
}
- (void)cursorAt:(NSEvent *)event {
    NSPoint p = [self convertPoint:event.locationInWindow fromView:nil];
    push_plain(EV_CURSOR, p.x, p.y, 0);
}
- (void)mouseMoved:(NSEvent *)event { [self cursorAt:event]; }
- (void)mouseDragged:(NSEvent *)event { [self cursorAt:event]; }
- (void)rightMouseDragged:(NSEvent *)event { [self cursorAt:event]; }
- (void)otherMouseDragged:(NSEvent *)event { [self cursorAt:event]; }
- (void)mouseDown:(NSEvent *)event { [self cursorAt:event]; }
- (void)magnifyWithEvent:(NSEvent *)event { push_plain(EV_PINCH, event.magnification, 0, 0); }

- (NSDragOperation)draggingEntered:(id<NSDraggingInfo>)sender { return NSDragOperationCopy; }
- (BOOL)performDragOperation:(id<NSDraggingInfo>)sender {
    NSArray<NSURL *> *urls = [sender.draggingPasteboard readObjectsForClasses:@[ NSURL.class ]
                                                                    options:@{NSPasteboardURLReadingFileURLsOnlyKey : @YES}];
    for (NSURL *url in urls) {
        TvEvent e = {0};
        e.kind = EV_DROP;
        push_event(e, url.path, nil);
    }
    return urls.count > 0;
}
@end

/* Los píxeles `0x00RRGGBB` pasan a una imagen que la vista pinta en el hilo principal. */
static uint64_t host_present(uint64_t pixels, uint64_t width, uint64_t height) {
    size_t bytes = (size_t)width * (size_t)height * 4;
    if (bytes == 0) return 0;
    void *copy = malloc(bytes);
    if (!copy) return 0;
    memcpy(copy, (const void *)(uintptr_t)pixels, bytes);
    dispatch_async(dispatch_get_main_queue(), ^{
      CFDataRef data = CFDataCreateWithBytesNoCopy(NULL, copy, (CFIndex)bytes, kCFAllocatorMalloc);
      CGDataProviderRef provider = CGDataProviderCreateWithCFData(data);
      CGColorSpaceRef space = CGColorSpaceCreateDeviceRGB();
      CGImageRef image = CGImageCreate(width, height, 8, 32, width * 4, space,
                                       (CGBitmapInfo)kCGImageAlphaNoneSkipFirst | kCGBitmapByteOrder32Little, provider,
                                       NULL, false, kCGRenderingIntentDefault);
      CGColorSpaceRelease(space);
      CGDataProviderRelease(provider);
      CFRelease(data);
      if (view.image) CGImageRelease(view.image);
      view.image = image;
      view.needsDisplay = YES;
    });
    return 0;
}

static uint64_t host_pick_file(uint64_t out, uint64_t capacity, uint64_t unused) {
    (void)unused;
    __block uint64_t len = 0;
    dispatch_sync(dispatch_get_main_queue(), ^{
      NSOpenPanel *panel = [NSOpenPanel openPanel];
      panel.canChooseDirectories = NO;
      panel.allowsMultipleSelection = NO;
      /* Por extensión, como el filtro de `rfd`. */
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wdeprecated-declarations"
      panel.allowedFileTypes = @[ @"pdf" ];
#pragma clang diagnostic pop
      if ([panel runModal] != NSModalResponseOK) return;
      const char *path = panel.URL.path.UTF8String;
      if (!path) return;
      size_t n = strlen(path);
      if (n <= capacity) {
          memcpy((void *)(uintptr_t)out, path, n);
          len = n;
      }
    });
    return len;
}

/* `Host`: las funciones que llama Blood. */
typedef struct {
    uint64_t next_event, present, pick_file, wake, open, load_place, save_place;
    /* Los botones y avisos de `host_linux.c`: aquí aún no hay. */
    uint64_t tell;
} TvHost;

static int program_argc;
static char **program_argv;
static TvHost host_table;

static pthread_mutex_t start_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t start_signal = PTHREAD_COND_INITIALIZER;
static int window_wanted;

/* El visor pide la ventana. Los modos sin ventana no llegan aquí y AppKit no se toca. */
static uint64_t host_open(uint64_t unused) {
    (void)unused;
    pthread_mutex_lock(&start_lock);
    window_wanted = 1;
    pthread_cond_signal(&start_signal);
    pthread_mutex_unlock(&start_lock);
    return 0;
}

static void *viewer_thread(void *arg) {
    (void)arg;
    uint64_t r = teseo_visor_run((uint64_t)program_argc, (uint64_t)(uintptr_t)program_argv,
                                 (uint64_t)(uintptr_t)&host_table);
    /* Si va bien no vuelve (sale como el `process::exit` de Rust); aquí solo llega un trap. */
    exit(r < 256 ? 101 : (int)(r - 256));
}

@interface TvDelegate : NSObject <NSApplicationDelegate, NSWindowDelegate>
@end

@implementation TvDelegate
- (BOOL)windowShouldClose:(NSWindow *)sender {
    push_plain(EV_CLOSE, 0, 0, 0);
    return NO;
}
- (void)windowDidExpose:(NSNotification *)note { push_plain(EV_REDRAW, 0, 0, 0); }
- (NSApplicationTerminateReply)applicationShouldTerminate:(NSApplication *)sender {
    push_plain(EV_CLOSE, 0, 0, 0);
    return NSTerminateCancel;
}
@end

static void build_menu(void) {
    NSMenu *bar = [NSMenu new];
    NSMenuItem *item = [NSMenuItem new];
    [bar addItem:item];
    NSMenu *menu = [NSMenu new];
    [menu addItemWithTitle:@"Ocultar Teseo" action:@selector(hide:) keyEquivalent:@"h"];
    NSMenuItem *others = [menu addItemWithTitle:@"Ocultar otros" action:@selector(hideOtherApplications:) keyEquivalent:@"h"];
    others.keyEquivalentModifierMask = NSEventModifierFlagCommand | NSEventModifierFlagOption;
    [menu addItemWithTitle:@"Mostrar todo" action:@selector(unhideAllApplications:) keyEquivalent:@""];
    [menu addItem:[NSMenuItem separatorItem]];
    [menu addItemWithTitle:@"Salir de Teseo" action:@selector(terminate:) keyEquivalent:@"q"];
    item.submenu = menu;
    NSApp.mainMenu = bar;
}

/* Crea la ventana de 1000×800 puntos y corre AppKit. Con `TESEO_VISOR_SIN_FOCO` (para las pruebas) se enseña sin
 * activar el programa. */
static void open_window(void) {
    [NSApplication sharedApplication];
    int quiet = getenv("TESEO_VISOR_SIN_FOCO") != NULL;
    NSApp.activationPolicy = quiet ? NSApplicationActivationPolicyAccessory : NSApplicationActivationPolicyRegular;
    static TvDelegate *delegate;
    delegate = [TvDelegate new];
    NSApp.delegate = delegate;
    build_menu();
    window = [[NSWindow alloc] initWithContentRect:NSMakeRect(0, 0, 1000, 800)
                                         styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable |
                                                   NSWindowStyleMaskMiniaturizable | NSWindowStyleMaskResizable
                                           backing:NSBackingStoreBuffered
                                             defer:NO];
    window.title = @"Teseo";
    window.delegate = delegate;
    view = [[TvView alloc] initWithFrame:NSMakeRect(0, 0, 1000, 800)];
    view.wantsLayer = YES;
    window.contentView = view;
    [view registerForDraggedTypes:@[ NSPasteboardTypeFileURL ]];
    NSTrackingArea *area = [[NSTrackingArea alloc]
        initWithRect:NSZeroRect
             options:NSTrackingMouseMoved | NSTrackingActiveInKeyWindow | NSTrackingInVisibleRect
               owner:view
            userInfo:nil];
    [view addTrackingArea:area];
    [window center];
    [window makeFirstResponder:view];
    if (quiet) {
        [window orderBack:nil];
    } else {
        [window makeKeyAndOrderFront:nil];
        [NSApp activateIgnoringOtherApps:YES];
    }
    [view reportSize];
}

int main(int argc, char **argv) {
    /* Como Rust: escribir en una tubería cerrada da un error, no una señal. */
    signal(SIGPIPE, SIG_IGN);
    program_argc = argc;
    program_argv = argv;
    host_table.next_event = (uint64_t)(uintptr_t)host_next_event;
    host_table.present = (uint64_t)(uintptr_t)host_present;
    host_table.pick_file = (uint64_t)(uintptr_t)host_pick_file;
    host_table.wake = (uint64_t)(uintptr_t)host_wake;
    host_table.open = (uint64_t)(uintptr_t)host_open;
    host_table.load_place = (uint64_t)(uintptr_t)host_load_place;
    host_table.save_place = (uint64_t)(uintptr_t)host_save_place;
    /* El programa corre en su hilo, con 64 MiB de pila; el principal espera por si pide ventana. */
    pthread_attr_t attr;
    pthread_attr_init(&attr);
    pthread_attr_setstacksize(&attr, 64 << 20);
    pthread_t thread;
    if (pthread_create(&thread, &attr, viewer_thread, NULL) != 0) return 101;
    pthread_attr_destroy(&attr);
    pthread_mutex_lock(&start_lock);
    while (!window_wanted) pthread_cond_wait(&start_signal, &start_lock);
    pthread_mutex_unlock(&start_lock);
    @autoreleasepool {
        open_window();
        [NSApp run];
    }
    return 0;
}
