// LiveBetter 屏保薄壳：纯 Objective-C，宿主进程（legacyScreenSaver）里不运行任何 Python。
//  - 预览窗格：本类直接原生渲染（壁纸 + 加粗标题 + 描述 + 时钟），离线数据来自
//    用户缓存或包内种子，任何失败都不会黑屏。
//  - 全屏放映：启动独立 helper 进程（Resources/LiveBetterHelper.app，自带 Python
//    运行时，与宿主完全隔离），薄壳只负责拉起/终止。
//  - 「屏幕保护程序选项…」：原生设置窗口（大类勾选 / 时长 / 代理 / 重试），
//    与 helper 共用 ~/Library/Application Support/LiveBetter/config.json。
#import <AppKit/AppKit.h>
#import <CoreImage/CoreImage.h>
#import <Foundation/Foundation.h>
#import <QuartzCore/QuartzCore.h>
#import <ScreenSaver/ScreenSaver.h>
#import <pwd.h>
#import <unistd.h>

static NSString *AppDirName = @"LiveBetter";

// 真实用户主目录：宿主 appex 沙箱会把 NSHomeDirectory() 指到容器
// （~/Library/Containers/com.apple.legacyScreenSaver/Data），读不到用户缓存
static NSString *LBRealHome(void) {
    struct passwd *pw = getpwuid(getuid());
    return pw && pw->pw_dir ? [NSString stringWithUTF8String:pw->pw_dir] : NSHomeDirectory();
}

static void LBLog(NSString *fmt, ...) NS_FORMAT_FUNCTION(1, 2);
static void LBLog(NSString *fmt, ...) {
    va_list ap; va_start(ap, fmt);
    NSString *msg = [[NSString alloc] initWithFormat:fmt arguments:ap];
    va_end(ap);
    NSLog(@"[LiveBetter] %@", msg);
    FILE *f = fopen("/tmp/livebetter_native.log", "a");
    if (f) { fprintf(f, "%s\n", msg.UTF8String); fclose(f); }
}

static NSString *LBConfigPath(void) {
    return [LBRealHome() stringByAppendingPathComponent:
            @"Library/Application Support/LiveBetter/config.json"];
}

static NSDictionary *LBReadJSON(NSString *path);

// 宿主 appex 沙箱禁止写真实主目录 → 保存失败时落到容器路径（helper 也能读）
static NSString *LBContainerConfigPath(void) {
    return [NSHomeDirectory() stringByAppendingPathComponent:
            @"Library/Application Support/LiveBetter/config.json"];
}

// 配置读取：真实主目录与容器两份里取修改时间更新的一份
static NSDictionary *LBReadConfigLatest(void) {
    NSString *paths[2] = {LBConfigPath(), LBContainerConfigPath()};
    NSDictionary *best = nil;
    NSDate *bestDate = nil;
    NSFileManager *fm = [NSFileManager defaultManager];
    for (int i = 0; i < 2; i++) {
        NSDictionary *d = LBReadJSON(paths[i]);
        if (!d) continue;
        NSDate *m = [fm attributesOfItemAtPath:paths[i] error:NULL].fileModificationDate;
        if (!best || (m && [m compare:bestDate] == NSOrderedDescending)) {
            best = d; bestDate = m;
        }
    }
    return best;
}
static NSString *LBCachePath(void) {
    return [LBRealHome() stringByAppendingPathComponent:
            @"Library/Application Support/LiveBetter/entries.json"];
}

static NSDictionary *LBReadJSON(NSString *path) {
    if (!path) return nil;
    NSData *d = [NSData dataWithContentsOfFile:path];
    if (!d) return nil;
    return [NSJSONSerialization JSONObjectWithData:d options:0 error:NULL];
}

static BOOL LBWriteJSON(id obj, NSString *path) {
    if ([NSJSONSerialization isValidJSONObject:obj]) {
        NSData *d = [NSJSONSerialization dataWithJSONObject:obj
                            options:NSJSONWritingPrettyPrinted error:NULL];
        if (d) return [d writeToFile:path atomically:YES];
    }
    return NO;
}

// 最近缓存的壁纸：真实主目录 wallpaper_*.jpg 中日期最新的，否则包内种子。
static NSImage *LBWallpaperImage(NSBundle *bundle) {
    NSString *dir = [LBRealHome() stringByAppendingPathComponent:
                     @"Library/Application Support/LiveBetter"];
    NSFileManager *fm = [NSFileManager defaultManager];
    NSArray *files = [fm contentsOfDirectoryAtPath:dir error:NULL];
    NSString *best = nil;
    for (NSString *name in files)
        if ([name hasPrefix:@"wallpaper_"] && [name hasSuffix:@".jpg"])
            if (!best || [name compare:best options:NSNumericSearch] == NSOrderedDescending)
                best = name;
    NSImage *img = nil;
    if (best) img = [[NSImage alloc] initWithContentsOfFile:
                     [dir stringByAppendingPathComponent:best]];
    if (!img) img = [[NSImage alloc] initWithContentsOfFile:
                     [bundle pathForResource:@"wallpaper" ofType:@"jpg"
                                inDirectory:@"data"]];
    return img;
}

@class LiveBetterSaverView;
@class SheetState;

#define SHEET_W 480.0
#define SHEET_H 560.0

// 薄壳所在 bundle（ScreenSaverView 无 bundle 属性，用类反查）
#define LBBundle() [NSBundle bundleForClass:[LiveBetterSaverView class]]

static NSTextField *LBLabelProxy(CGFloat size);

#pragma mark - 设置窗口状态

@interface SheetState : NSObject
@property (nonatomic, weak) LiveBetterSaverView *owner;
@property (nonatomic, strong) NSWindow *window;
@property (nonatomic, strong) NSMapTable *checks;           // NSButton → 节号（强引用，键不可拷贝）
@property (nonatomic, strong) NSPopUpButton *duration;
@property (nonatomic, strong) NSArray *durations;
@property (nonatomic, strong) NSTextField *proxyField;
@property (nonatomic, strong) NSPopUpButton *retries;
@property (nonatomic, strong) NSSlider *blur;
@property (nonatomic, strong) NSTextField *blurPct;
@property (nonatomic, strong) NSTextField *hintField;
@property (nonatomic, strong) NSButton *chkBook;
@property (nonatomic, strong) NSButton *chkLaws;
@property (nonatomic, strong) NSPopUpButton *srcPopup;
@property (nonatomic, copy) NSString *currentSrc;   // 列表正在编辑的数据源 "book"/"laws"
@property (nonatomic, strong) NSDictionary *cfg;
- (instancetype)initWithOwner:(LiveBetterSaverView *)owner;
- (NSWindow *)buildWindow;
- (void)saveConfig;
@end

#pragma mark - 薄壳主类

@interface LiveBetterSaverView : ScreenSaverView
@property (nonatomic, strong) NSDictionary *cfg;
@property (nonatomic, strong) NSArray *entries;      // [{sec,title,desc,grade,ratio}]
@property (nonatomic, strong) NSArray *sections;     // [{no,title,count}]
@property (nonatomic, assign) NSInteger index;
@property (nonatomic, strong) NSImage *wallpaper;
@property (nonatomic, strong) NSImage *blurredWallpaper;
@property (nonatomic, strong) NSDate *shownSince;
@property (nonatomic, assign) BOOL viewsBuilt;
@property (nonatomic, strong) NSTimer *ownTimer;   // 自建秒级定时器（不依赖宿主生命周期）
@property (nonatomic, strong) SheetState *sheetState;
// 预览文本控件
@property (nonatomic, strong) NSTextField *metaField;
@property (nonatomic, strong) NSTextField *titleField;
@property (nonatomic, strong) NSTextField *descField;
@property (nonatomic, strong) NSTextField *clockField;
@property (nonatomic, strong) NSTextField *creditField;
@end

@implementation LiveBetterSaverView

- (instancetype)initWithFrame:(NSRect)frame isPreview:(BOOL)isPreview {
    self = [super initWithFrame:frame isPreview:isPreview];
    if (self) {
        LBLog(@"init preview=%d frame=%.0fx%.0f", isPreview, frame.size.width, frame.size.height);
        [self setAnimationTimeInterval:1.0];
        self.cfg = [self loadConfig];
        [self loadDataOffline];
        self.shownSince = [NSDate date];
        __weak LiveBetterSaverView *weakSelf = self;
        self.ownTimer = [NSTimer scheduledTimerWithTimeInterval:1.0 repeats:YES
                                                          block:^(NSTimer *t) {
            [weakSelf lbTick];
        }];
    }
    return self;
}

// ------------------------------------------------------------ 数据

- (NSDictionary *)loadConfig {
    NSDictionary *d = LBReadConfigLatest();
    if (!d) d = @{};
    NSMutableDictionary *cfg = [NSMutableDictionary dictionary];
    cfg[@"sections"] = d[@"sections"] ?: @[];
    cfg[@"duration_minutes"] = d[@"duration_minutes"] ?: @10;
    cfg[@"proxy"] = d[@"proxy"] ?: @"";
    cfg[@"retries"] = d[@"retries"] ?: @3;
    return cfg;
}

- (NSDictionary *)loadDataSource {
    NSDictionary *cache = LBReadJSON(LBCachePath());
    if (cache) return cache;
    NSString *seed = [LBBundle() pathForResource:@"entries" ofType:@"json"
                                    inDirectory:@"data"];
    LBLog(@"cache miss, seed=%@ path=%@", seed ?: @"nil",
          LBBundle().bundlePath);
    return LBReadJSON(seed);
}

- (NSDictionary *)loadLawsSource {
    NSString *p = [LBRealHome() stringByAppendingPathComponent:
                   @"Library/Application Support/LiveBetter/laws.json"];
    NSDictionary *d = LBReadJSON(p);
    if (d) return d;
    return LBReadJSON([LBBundle() pathForResource:@"laws" ofType:@"json"
                                     inDirectory:@"data"]);
}

// 载入一个数据源的节与条目：按 cfg.sources[key] 的 enabled/sections 过滤
- (void)takeSource:(NSDictionary *)data srcKey:(NSString *)key {
    NSDictionary *sources = self.cfg[@"sources"];
    NSDictionary *scfg = [sources isKindOfClass:[NSDictionary class]]
                         ? (sources[key] ?: @{}) : @{};
    BOOL enabled = YES;
    if ([scfg[@"enabled"] isKindOfClass:[NSNumber class]])
        enabled = [scfg[@"enabled"] boolValue];
    if (!enabled) return;
    NSArray *wanted = [scfg[@"sections"] isKindOfClass:[NSArray class]]
                      ? scfg[@"sections"] : @[];
    NSMutableArray *meta = [self.sections mutableCopy] ?: [NSMutableArray array];
    self.sections = meta;
    for (NSDictionary *sec in data[@"sections"] ?: @[]) {
        NSNumber *no = [sec[@"no"] isKindOfClass:[NSNumber class]] ? sec[@"no"] : @0;
        // 种子精简结构没有 count 键，从 entries 现算
        NSNumber *count = [sec[@"count"] isKindOfClass:[NSNumber class]] ? sec[@"count"] : nil;
        if (!count) {
            NSArray *es = sec[@"entries"];
            count = @([es isKindOfClass:[NSArray class]] ? es.count : 0);
        }
        [meta addObject:@{@"no": no, @"title": sec[@"title"] ?: @"",
                          @"count": count, @"src": key}];
        if (wanted.count && ![wanted containsObject:no]) continue;
        for (NSDictionary *e in sec[@"entries"] ?: @[]) {
            NSMutableDictionary *m = [e mutableCopy];
            m[@"sec"] = sec[@"title"] ?: @"";
            m[@"no"] = no;
            m[@"source"] = key;
            [(NSMutableArray *)self.entries addObject:m];
        }
    }
}

- (void)loadDataOffline {
    self.sections = @[];
    self.entries = [NSMutableArray array];
    [self takeSource:[self loadDataSource] srcKey:@"book"];
    [self takeSource:[self loadLawsSource] srcKey:@"laws"];
    NSDictionary *src = [self loadDataSource];
    self.wallpaper = LBWallpaperImage(LBBundle());
    self.blurredWallpaper = [self blurredImageFromImage:self.wallpaper
                                                 radius:[(NSNumber *)self.cfg[@"blur_radius"] doubleValue]];
    self.index = ((NSMutableArray *)self.entries).count ? arc4random_uniform((u_int32_t)((NSMutableArray *)self.entries).count) : 0;
    LBLog(@"loaded sections=%lu entries=%lu wallpaper=%@ blur=%@ home=%@ nsHome=%@",
          (unsigned long)self.sections.count, (unsigned long)((NSMutableArray *)self.entries).count,
          self.wallpaper ? @"yes" : @"no",
          self.blurredWallpaper ? @"ok" : @"plain",
          LBRealHome(), NSHomeDirectory());
}

// ------------------------------------------------------------ 生命周期

- (void)startAnimation {
    [super startAnimation];
    LBLog(@"startAnimation preview=%d", self.isPreview);
    // 预览与全屏都由薄壳原生渲染，不依赖任何子进程
    [self buildPreviewViews];
    [self showEntryAtIndex:self.index];
}

- (void)stopAnimation {
    LBLog(@"stopAnimation");
    [self.ownTimer invalidate];
    self.ownTimer = nil;
    [super stopAnimation];
}

- (void)dealloc {
    [self.ownTimer invalidate];
}

// 每秒 tick：刷新时钟；按停留时长轮换条目（预览 10 秒，全屏按配置分钟数）
- (void)lbTick {
    if (!self.viewsBuilt || !self.entries.count) return;
    NSDateFormatter *fmt = [[NSDateFormatter alloc] init];
    [fmt setDateFormat:@"HH:mm"];
    [self.clockField setStringValue:[fmt stringFromDate:[NSDate date]]];
    NSTimeInterval held = [[NSDate date] timeIntervalSinceDate:self.shownSince];
    double minutes = [(NSNumber *)self.cfg[@"duration_minutes"] doubleValue];
    NSTimeInterval limit = self.isPreview ? 10.0 : MAX(60.0, minutes * 60.0);
    if (held >= limit) {
        self.index = (self.index + 1 + arc4random_uniform((u_int32_t)MAX(1, self.entries.count - 1)))
                     % (NSInteger)self.entries.count;
        [self showEntryAtIndex:self.index];
    }
}

// CIFilter 高斯模糊（原生，无 PIL）；失败时返回原图
- (NSImage *)blurredImageFromImage:(NSImage *)img radius:(double)radius {
    if (!img || radius <= 0) return img;
    @try {
        CGImageRef src = [img CGImageForProposedRect:NULL context:nil hints:nil];
        if (!src) return img;
        CIImage *ci = [CIImage imageWithCGImage:src];
        if (!ci) return img;
        CIFilter *blur = [CIFilter filterWithName:@"CIGaussianBlur"];
        [blur setValue:ci forKey:kCIInputImageKey];
        [blur setValue:@(radius) forKey:kCIInputRadiusKey];
        CIImage *out = blur.outputImage;
        if (!out) return img;
        out = [[out imageByClampingToExtent] imageByCroppingToRect:ci.extent];
        CIContext *ctx = [CIContext contextWithOptions:nil];
        CGImageRef cg = [ctx createCGImage:out fromRect:out.extent];
        if (!cg) return img;
        NSImage *res = [[NSImage alloc] initWithCGImage:cg size:NSZeroSize];
        CGImageRelease(cg);
        return res ?: img;
    } @catch (NSException *e) {
        LBLog(@"blur failed: %@", e.reason);
        return img;
    }
}

// ------------------------------------------------------------ 预览渲染

- (NSTextField *)LBLabelWithSize:(CGFloat)size color:(NSColor *)color {
    NSTextField *tf = [[NSTextField alloc] initWithFrame:NSZeroRect];
    tf.bezeled = NO; tf.editable = NO; tf.selectable = NO; tf.drawsBackground = NO;
    tf.font = [NSFont fontWithName:@"PingFangSC-Regular" size:size]
              ?: [NSFont systemFontOfSize:size];
    tf.textColor = color;
    tf.lineBreakMode = NSLineBreakByWordWrapping;
    tf.wantsLayer = YES;
    tf.layer.shadowColor = [NSColor blackColor].CGColor;
    tf.layer.shadowOpacity = 0.55;
    tf.layer.shadowRadius = 4;
    tf.layer.shadowOffset = CGSizeMake(0, 2);
    return tf;
}

- (void)buildPreviewViews {
    if (self.viewsBuilt) return;
    NSRect f = self.bounds;
    CGFloat w = f.size.width, h = f.size.height;
    if (w < 2 || h < 2) return;

    NSTextField *meta = [self LBLabelWithSize:MAX(10, h * 0.020)
                                        color:[NSColor colorWithWhite:1.0 alpha:0.72]];
    [meta setFrame:NSMakeRect(w * 0.085, h * 0.62, w * 0.80, h * 0.045)];
    NSTextField *title = [self LBLabelWithSize:MAX(14, h * 0.060)
                                         color:[NSColor colorWithWhite:1.0 alpha:0.97]];
    title.font = [NSFont fontWithName:@"PingFangSC-Semibold" size:MAX(14, h * 0.060)]
                 ?: [NSFont fontWithName:@"PingFangSC-Medium" size:MAX(14, h * 0.060)]
                 ?: [NSFont boldSystemFontOfSize:MAX(14, h * 0.060)];
    [title setFrame:NSMakeRect(w * 0.085, h * 0.40, w * 0.80, h * 0.20)];
    NSTextField *desc = [self LBLabelWithSize:MAX(10, h * 0.030)
                                        color:[NSColor colorWithWhite:1.0 alpha:0.80]];
    [desc setFrame:NSMakeRect(w * 0.085, h * 0.16, w * 0.80, h * 0.24)];
    NSTextField *clock = [self LBLabelWithSize:MAX(9, h * 0.020)
                                         color:[NSColor colorWithWhite:1.0 alpha:0.55]];
    [clock setFrame:NSMakeRect(w * 0.085, h * 0.05, w * 0.3, h * 0.04)];
    NSTextField *credit = [self LBLabelWithSize:MAX(9, h * 0.018)
                                          color:[NSColor colorWithWhite:1.0 alpha:0.42]];
    credit.alignment = NSTextAlignmentRight;
    [credit setFrame:NSMakeRect(w * 0.085, h * 0.03, w * 0.80, h * 0.035)];
    [credit setStringValue:@"高性价比人生指南 · 每日更新"];

    self.metaField = meta; self.titleField = title; self.descField = desc;
    self.clockField = clock; self.creditField = credit;
    [self addSubview:meta]; [self addSubview:title]; [self addSubview:desc];
    [self addSubview:clock]; [self addSubview:credit];
    self.viewsBuilt = YES;
    LBLog(@"preview views built");
}

- (void)showEntryAtIndex:(NSInteger)i {
    if (!self.viewsBuilt) return;
    if (!self.entries.count) {
        [self.titleField setStringValue:@"好好生活"];
        [self.descField setStringValue:@"正在获取最新内容……"];
        return;
    }
    NSDictionary *e = self.entries[i % (NSInteger)self.entries.count];
    NSMutableString *meta = [NSMutableString string];
    NSString *sec = e[@"sec"];
    if (sec.length) [meta appendString:sec];
    NSString *grade = e[@"grade"];
    if ([grade isKindOfClass:[NSString class]] && grade.length && ![grade isEqualToString:@"-"])
        [meta appendFormat:@"   %@ 级", grade];
    NSString *ratio = e[@"ratio"];
    if ([ratio isKindOfClass:[NSString class]] && ratio.length)
        [meta appendFormat:@"   性价比 %@", ratio];
    [self.metaField setStringValue:meta];
    [self.titleField setStringValue:e[@"title"] ?: @""];
    NSString *desc = e[@"desc"] ?: @"";
    if (desc.length > 400) desc = [desc substringToIndex:400];
    [self.descField setStringValue:desc];
    NSDateFormatter *fmt = [[NSDateFormatter alloc] init];
    [fmt setDateFormat:@"HH:mm"];
    [self.clockField setStringValue:[fmt stringFromDate:[NSDate date]]];
    self.shownSince = [NSDate date];
    [self setNeedsDisplay:YES];
}

- (void)drawRect:(NSRect)rect {
    [[NSColor colorWithCalibratedWhite:0.06 alpha:1.0] setFill];
    NSBezierPath *bg = [NSBezierPath bezierPathWithRect:rect];
    [bg fill];
    NSImage *wp = self.blurredWallpaper ?: self.wallpaper;
    if (wp) {
        NSRect f = self.bounds;
        NSSize s = wp.size;
        if (s.width > 0 && s.height > 0) {
            CGFloat scale = MAX(f.size.width / s.width, f.size.height / s.height);
            NSRect draw = NSMakeRect(f.origin.x + (f.size.width - s.width * scale) / 2.0,
                                     f.origin.y + (f.size.height - s.height * scale) / 2.0,
                                     s.width * scale, s.height * scale);
            [wp drawInRect:draw fromRect:NSZeroRect
                       operation:NSCompositingOperationSourceOver fraction:1.0];
            [[NSColor colorWithCalibratedWhite:0.0 alpha:0.45] setFill];
            [bg fill];
        }
    }
}

// ------------------------------------------------------------ 设置窗口

- (BOOL)hasConfigureSheet { return YES; }

- (NSWindow *)configureSheet {
    LBLog(@"configureSheet requested");
    SheetState *st = [[SheetState alloc] initWithOwner:self];
    self.sheetState = st;
    return [st buildWindow];
}

- (void)sheetDidEnd:(NSWindow *)sheet returnCode:(NSInteger)code {
    if (code == NSModalResponseOK) {
        [self.sheetState saveConfig];
        self.cfg = [self loadConfig];
        [self loadDataOffline];
        if (self.viewsBuilt) [self showEntryAtIndex:self.index];
    }
    self.sheetState = nil;
    [sheet orderOut:nil];
}

@end

#pragma mark - 设置窗口实现

@implementation SheetState

- (instancetype)initWithOwner:(LiveBetterSaverView *)owner {
    self = [super init];
    if (self) {
        self.owner = owner;
        self.cfg = owner.cfg;
        self.checks = [NSMapTable strongToStrongObjectsMapTable];
        self.durations = @[@1, @5, @10, @15, @20, @30, @45, @60];
    }
    return self;
}

- (NSRect)rectAtTop:(CGFloat)yTop left:(CGFloat)left width:(CGFloat)w height:(CGFloat)h {
    // 用固定常量定位，不依赖运行时 bounds（宿主里 contentView 尺寸可能变化）
    return NSMakeRect(left, SHEET_H - yTop - h, w, h);
}

- (NSWindow *)buildWindow {
    CGFloat W = SHEET_W, H = SHEET_H;
    NSWindow *win = [[NSWindow alloc] initWithContentRect:NSMakeRect(0, 0, W, H)
        styleMask:NSTitledWindowMask | NSClosableWindowMask
        backing:NSBackingStoreBuffered defer:NO];
    win.title = @"好好生活屏保 · 设置";
    self.window = win;  // 必须先赋值：下面 rectAtTop 依赖 self.window.contentView.bounds
    NSView *c = win.contentView;

    NSTextField *lbl = LBLabelProxy(13);
    lbl.stringValue = @"内容来源（勾选启用；列表编辑该源的大类，不勾选大类 = 全部）";
    [lbl setFrame:[self rectAtTop:14 left:20 width:430 height:20]];
    [c addSubview:lbl];

    // 来源行：两个源开关 + 当前编辑的下拉
    NSDictionary *sources = [self.cfg[@"sources"] isKindOfClass:[NSDictionary class]]
                            ? self.cfg[@"sources"] : @{};
    self.chkBook = [[NSButton alloc] initWithFrame:NSZeroRect];
    self.chkBook.title = @"人生指南";
    self.chkBook.buttonType = NSButtonTypeSwitch;
    self.chkBook.bezelStyle = NSBezelStyleRounded;
    [self.chkBook setFrame:[self rectAtTop:40 left:20 width:90 height:24]];
    [self.chkBook setState:([(sources[@"book"] ?: @{})[@"enabled"] isKindOfClass:[NSNumber class]]
                            ? ([sources[@"book"][@"enabled"] boolValue] ? NSControlStateValueOn : NSControlStateValueOff)
                            : NSControlStateValueOn)];
    [c addSubview:self.chkBook];
    self.chkLaws = [[NSButton alloc] initWithFrame:NSZeroRect];
    self.chkLaws.title = @"法律法规";
    self.chkLaws.buttonType = NSButtonTypeSwitch;
    self.chkLaws.bezelStyle = NSBezelStyleRounded;
    [self.chkLaws setFrame:[self rectAtTop:40 left:110 width:90 height:24]];
    [self.chkLaws setState:([(sources[@"laws"] ?: @{})[@"enabled"] isKindOfClass:[NSNumber class]]
                            ? ([sources[@"laws"][@"enabled"] boolValue] ? NSControlStateValueOn : NSControlStateValueOff)
                            : NSControlStateValueOff)];
    [c addSubview:self.chkLaws];
    lbl = LBLabelProxy(12);
    lbl.stringValue = @"编辑";
    [lbl setFrame:[self rectAtTop:44 left:230 width:32 height:16]];
    [c addSubview:lbl];
    self.srcPopup = [[NSPopUpButton alloc] initWithFrame:NSZeroRect];
    [self.srcPopup setFrame:[self rectAtTop:40 left:262 width:120 height:26]];
    [self.srcPopup addItemWithTitle:@"人生指南"];
    [self.srcPopup addItemWithTitle:@"法律法规"];
    [self.srcPopup selectItemAtIndex:0];
    self.srcPopup.target = self; self.srcPopup.action = @selector(sourceSwitched:);
    [c addSubview:self.srcPopup];
    self.currentSrc = @"book";

    // 节勾选列表（滚动区）：yTop 64 → 364
    NSScrollView *scroll = [[NSScrollView alloc] initWithFrame:NSZeroRect];
    [scroll setFrame:[self rectAtTop:64 left:20 width:W - 40 height:300]];
    scroll.hasVerticalScroller = YES;
    scroll.borderType = NSBezelBorder;
    [self populateListIntoScroll:scroll];
    [c addSubview:scroll];

    lbl = LBLabelProxy(13);
    lbl.stringValue = @"每条显示";
    [lbl setFrame:[self rectAtTop:378 left:20 width:70 height:20]];
    [c addSubview:lbl];
    self.duration = [[NSPopUpButton alloc] initWithFrame:NSZeroRect];
    [self.duration setFrame:[self rectAtTop:376 left:90 width:100 height:26]];
    NSNumber *cur = self.cfg[@"duration_minutes"];
    for (NSNumber *d in self.durations)
        [self.duration addItemWithTitle:[NSString stringWithFormat:@"%@ 分钟", d]];
    NSInteger idx = [self.durations indexOfObject:cur];
    if (idx == NSNotFound) idx = 2;
    [self.duration selectItemAtIndex:idx];
    [c addSubview:self.duration];

    lbl = LBLabelProxy(13);
    lbl.stringValue = @"代理地址";
    [lbl setFrame:[self rectAtTop:408 left:20 width:70 height:20]];
    [c addSubview:lbl];
    self.proxyField = [[NSTextField alloc] initWithFrame:NSZeroRect];
    [self.proxyField setFrame:[self rectAtTop:406 left:90 width:280 height:24]];
    self.proxyField.placeholderString = @"http://127.0.0.1:7890，留空用系统代理";
    self.proxyField.stringValue = self.cfg[@"proxy"] ?: @"";
    [c addSubview:self.proxyField];

    lbl = LBLabelProxy(13);
    lbl.stringValue = @"重试";
    [lbl setFrame:[self rectAtTop:438 left:20 width:70 height:20]];
    [c addSubview:lbl];
    self.retries = [[NSPopUpButton alloc] initWithFrame:NSZeroRect];
    [self.retries setFrame:[self rectAtTop:436 left:90 width:80 height:26]];
    for (int i = 1; i <= 10; i++)
        [self.retries addItemWithTitle:[NSString stringWithFormat:@"%d", i]];
    NSInteger retries = [(NSNumber *)self.cfg[@"retries"] intValue];
    [self.retries selectItemAtIndex:MAX(0, retries - 1)];
    [c addSubview:self.retries];

    // 背景模糊（百分比 ↔ 半径：0-100% ↔ 0-60px）
    lbl = LBLabelProxy(13);
    lbl.stringValue = @"背景模糊";
    [lbl setFrame:[self rectAtTop:468 left:20 width:70 height:20]];
    [c addSubview:lbl];
    self.blur = [[NSSlider alloc] initWithFrame:NSZeroRect];
    [self.blur setFrame:[self rectAtTop:468 left:90 width:280 height:22]];
    self.blur.minValue = 0; self.blur.maxValue = 100;
    self.blur.continuous = YES;
    self.blur.target = self; self.blur.action = @selector(blurChanged:);
    [c addSubview:self.blur];
    self.blurPct = LBLabelProxy(12);
    [self.blurPct setFrame:[self rectAtTop:468 left:W - 70 width:50 height:20]];
    [c addSubview:self.blurPct];
    double radius = [(NSNumber *)self.cfg[@"blur_radius"] doubleValue];
    if (radius <= 0) radius = 24;
    self.blur.doubleValue = radius / 0.6;
    self.blurPct.stringValue = [NSString stringWithFormat:@"%d%%",
                                (int)lround(self.blur.doubleValue)];

    NSButton *ok = [[NSButton alloc] initWithFrame:NSZeroRect];
    ok.title = @"保存"; ok.bezelStyle = NSBezelStyleRounded; ok.keyEquivalent = @"\r";
    [ok setFrame:[self rectAtTop:500 left:W - 92 width:72 height:30]];
    ok.target = self; ok.action = @selector(saveTapped:);
    [c addSubview:ok];
    NSButton *cancel = [[NSButton alloc] initWithFrame:NSZeroRect];
    cancel.title = @"取消"; cancel.bezelStyle = NSBezelStyleRounded;
    cancel.keyEquivalent = @"\e";
    [cancel setFrame:[self rectAtTop:500 left:W - 172 width:72 height:30]];
    cancel.target = self; cancel.action = @selector(cancelTapped:);
    [c addSubview:cancel];

    NSButton *upd = [[NSButton alloc] initWithFrame:NSZeroRect];
    upd.title = @"立即更新数据";
    upd.bezelStyle = NSBezelStyleRounded;
    [upd setFrame:[self rectAtTop:500 left:20 width:110 height:30]];
    upd.target = self; upd.action = @selector(updateTapped:);
    [c addSubview:upd];
    self.hintField = LBLabelProxy(11);
    self.hintField.textColor = NSColor.secondaryLabelColor;
    [self.hintField setFrame:[self rectAtTop:507 left:140 width:160 height:16]];
    self.hintField.stringValue = @"";
    [c addSubview:self.hintField];

    self.window = win;
    return win;
}

// 按当前编辑的数据源重建大类勾选列表
- (void)populateListIntoScroll:(NSScrollView *)scroll {
    CGFloat W = SHEET_W;
    for (NSView *v in scroll.documentView.subviews)
        [v removeFromSuperview];
    self.checks = [NSMapTable strongToStrongObjectsMapTable];
    NSMutableArray *secs = [NSMutableArray array];
    for (NSDictionary *sec in self.owner.sections)
        if ([sec[@"src"] isEqualToString:self.currentSrc])
            [secs addObject:sec];
    NSView *list = [[NSView alloc] initWithFrame:NSMakeRect(0, 0, W - 56, MAX(26, secs.count * 26))];
    CGFloat yy = list.bounds.size.height - 26;
    NSDictionary *sources = [self.cfg[@"sources"] isKindOfClass:[NSDictionary class]]
                            ? self.cfg[@"sources"] : @{};
    id wantedRaw = (sources[self.currentSrc] ?: @{})[@"sections"];
    NSArray *wanted = [wantedRaw isKindOfClass:[NSArray class]] ? wantedRaw : @[];
    for (NSDictionary *sec in secs) {
        NSButton *btn = [[NSButton alloc] initWithFrame:NSMakeRect(4, yy, W - 64, 24)];
        btn.title = [NSString stringWithFormat:@"%@（%lu 条）",
                     sec[@"title"],
                     (unsigned long)[(NSNumber *)sec[@"count"] unsignedLongValue]];
        btn.buttonType = NSButtonTypeSwitch;
        btn.bezelStyle = NSBezelStyleRounded;
        [btn setState:(wanted.count == 0 || [wanted containsObject:sec[@"no"]])
         ? NSControlStateValueOn : NSControlStateValueOff];
        [list addSubview:btn];
        [self.checks setObject:@{@"src": sec[@"src"], @"no": sec[@"no"]} forKey:btn];
        yy -= 26;
    }
    scroll.documentView = list;
    [[scroll contentView] scrollToPoint:
        NSMakePoint(0, MAX(0, list.bounds.size.height - scroll.contentView.bounds.size.height))];
}

- (void)sourceSwitched:(id)sender {
    self.currentSrc = [self.srcPopup indexOfSelectedItem] == 1 ? @"laws" : @"book";
    for (NSView *v in self.window.contentView.subviews)
        if ([v isKindOfClass:[NSScrollView class]])
            [self populateListIntoScroll:(NSScrollView *)v];
}

// 尝试启动独立 helper 进程更新数据（宿主沙箱可能禁止 spawn，失败时给提示）
- (void)updateTapped:(id)sender {
    NSString *appPath = [LBBundle() pathForResource:@"LiveBetterHelper" ofType:@"app"];
    if (!appPath) { self.hintField.stringValue = @"找不到 LiveBetterHelper.app"; return; }
    NSString *exe = [appPath stringByAppendingPathComponent:@"Contents/MacOS/LiveBetterHelper"];
    NSTask *t = [[NSTask alloc] init];
    t.executableURL = [NSURL fileURLWithPath:exe];
    t.arguments = @[@"--update"];
    NSError *err = nil;
    if ([t launchAndReturnError:&err]) {
        self.hintField.stringValue = @"更新进程已启动，请稍后重新打开设置查看数据";
        LBLog(@"update helper launched");
    } else {
        self.hintField.stringValue = [NSString stringWithFormat:@"无法在屏保内启动更新：%@。请在终端手动运行「open %@ --args --update」", err.localizedDescription, appPath];
        LBLog(@"update helper failed: %@", err);
    }
}

- (void)saveTapped:(id)sender {
    [self saveConfig];
    LiveBetterSaverView *owner = self.owner;
    NSWindow *win = self.window;
    [[NSApplication sharedApplication] endSheet:win];
    [owner sheetDidEnd:win returnCode:NSModalResponseOK];
}

- (void)cancelTapped:(id)sender {
    LiveBetterSaverView *owner = self.owner;
    NSWindow *win = self.window;
    [[NSApplication sharedApplication] endSheet:win];
    [owner sheetDidEnd:win returnCode:NSModalResponseCancel];
}

- (void)blurChanged:(id)sender {
    self.blurPct.stringValue = [NSString stringWithFormat:@"%d%%",
                                (int)lround(self.blur.doubleValue)];
}

- (void)saveConfig {
    NSMutableDictionary *cfg = [LBReadConfigLatest() ?: @{} mutableCopy];
    cfg[@"duration_minutes"] = self.durations[self.duration.indexOfSelectedItem];
    cfg[@"proxy"] = self.proxyField.stringValue;
    cfg[@"retries"] = @(self.retries.indexOfSelectedItem + 1);
    cfg[@"blur_radius"] = @(MAX(0, (int)lround(self.blur.doubleValue * 0.6)));
    // 双数据源：勾选列表按源归组
    NSMutableArray *bookSecs = [NSMutableArray array];
    NSMutableArray *lawsSecs = [NSMutableArray array];
    for (NSButton *btn in self.checks) {
        NSDictionary *tag = [self.checks objectForKey:btn];
        if (!tag || btn.state != NSControlStateValueOn) continue;
        [(NSMutableArray *)([tag[@"src"] isEqualToString:@"laws"] ? lawsSecs : bookSecs)
         addObject:tag[@"no"]];
    }
    cfg[@"sources"] = @{
        @"book": @{@"enabled": @(self.chkBook.state == NSControlStateValueOn),
                   @"sections": bookSecs},
        @"laws": @{@"enabled": @(self.chkLaws.state == NSControlStateValueOn),
                   @"sections": lawsSecs},
    };
    cfg[@"sections"] = bookSecs;  // 兼容旧字段（只存人生指南的大类）
    // 沙箱里真实主目录写不进（静默失败），回退容器路径
    BOOL ok = LBWriteJSON(cfg, LBConfigPath());
    NSString *where = @"real-home";
    if (!ok) {
        ok = LBWriteJSON(cfg, LBContainerConfigPath());
        where = @"container";
    }
    LBLog(@"config saved=%d at %@ book=%@ laws=%@", ok, where, bookSecs, lawsSecs);
}

@end

static NSTextField *LBLabelProxy(CGFloat size) {
    NSTextField *tf = [[NSTextField alloc] initWithFrame:NSZeroRect];
    tf.bezeled = NO; tf.editable = NO; tf.drawsBackground = NO;
    tf.font = [NSFont systemFontOfSize:size];
    // 动态颜色：真实宿主里按明暗外观正确解析（离屏快照发白是伪影）
    tf.textColor = NSColor.labelColor;
    return tf;
}
