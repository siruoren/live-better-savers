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

// 右下角页脚：当前年月日 + 周几（如「2026年12月9日 星期二」）
static NSString *LBDateText(void) {
    NSDateFormatter *fmt = [[NSDateFormatter alloc] init];
    fmt.locale = [[NSLocale alloc] initWithLocaleIdentifier:@"zh_CN"];
    [fmt setDateFormat:@"yyyy年M月d日 EEEE"];
    return [fmt stringFromDate:[NSDate date]];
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
#define SHEET_H 590.0

// 薄壳所在 bundle（ScreenSaverView 无 bundle 属性，用类反查）
#define LBBundle() [NSBundle bundleForClass:[LiveBetterSaverView class]]

static NSTextField *LBLabelProxy(CGFloat size);

#pragma mark - 设置窗口状态

// 翻转文档视图：滚动区初始位置 = 列表顶部
@interface LBFlippedView : NSView
@end

@interface SheetState : NSObject
@property (nonatomic, weak) LiveBetterSaverView *owner;
@property (nonatomic, strong) NSWindow *window;
// 条目树状态：key = "book" 或法律部名（状态存这里，展开/收起重建控件不丢失）
@property (nonatomic, strong) NSMutableArray *model;             // [{key,name,secs:[{no,title,count}]}]
@property (nonatomic, strong) NSMutableSet *expanded;            // 展开的条目 key
@property (nonatomic, strong) NSMutableDictionary *entryState;   // key → @(启用)
@property (nonatomic, strong) NSMutableDictionary *masterState;  // key → @(全选框勾选)
@property (nonatomic, strong) NSMutableDictionary *childState;   // key → {no: @(勾选)}
// 当前可见控件 → 状态键的映射（仅回调定位用；NSButton 不支持 NSCopying，用 NSMapTable）
@property (nonatomic, strong) NSMapTable *nameBtns;     // NSButton → key
@property (nonatomic, strong) NSMapTable *entryBtns;    // NSButton → key
@property (nonatomic, strong) NSMapTable *masterBtns;   // NSButton → key
@property (nonatomic, strong) NSMapTable *childBtns;    // NSButton → {key,no}
@property (nonatomic, strong) NSScrollView *scroll;
@property (nonatomic, strong) NSPopUpButton *duration;
@property (nonatomic, strong) NSArray *durations;
@property (nonatomic, strong) NSTextField *proxyField;
@property (nonatomic, strong) NSPopUpButton *retries;
@property (nonatomic, strong) NSSlider *blur;
@property (nonatomic, strong) NSTextField *blurPct;
@property (nonatomic, strong) NSTextField *hintField;
@property (nonatomic, strong) NSButton *updateBtn;
@property (nonatomic, strong) NSPopUpButton *orderPopup;    // 显示顺序：随机/顺序
@property (nonatomic, strong) NSPopUpButton *transPopup;    // 切换效果：覆盖/淡化/直接
@property (nonatomic, assign) BOOL shuffleMode;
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
        LBLog(@"init preview=%d frame=%.0fx%.0f build=%s %s", isPreview,
              frame.size.width, frame.size.height, __DATE__, __TIME__);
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
    // 完整读回 sources（settings 保存的条目树勾选），预览按其过滤
    cfg[@"sources"] = [d[@"sources"] isKindOfClass:[NSDictionary class]]
                      ? d[@"sources"] : @{};
    cfg[@"duration_minutes"] = d[@"duration_minutes"] ?: @10;
    // 每条停留秒数：新字段优先，旧 duration_minutes 换算；最小 10 秒
    double secs = [(NSNumber *)d[@"duration_seconds"] doubleValue];
    if (secs <= 0) secs = [(NSNumber *)d[@"duration_minutes"] doubleValue] * 60.0;
    cfg[@"duration_seconds"] = @(MAX(10.0, secs));
    cfg[@"proxy"] = d[@"proxy"] ?: @"";
    cfg[@"retries"] = d[@"retries"] ?: @3;
    cfg[@"blur_radius"] = d[@"blur_radius"] ?: @12;
    cfg[@"shuffle"] = d[@"shuffle"] ?: @YES;  // YES=随机 NO=顺序
    cfg[@"data_updated_at"] = d[@"data_updated_at"] ?: @0;  // 最近一次更新成功时间
    // 切换效果：cover=覆盖 fade=淡化 none=直接切换，非法值回退 cover
    NSString *trans = d[@"transition"];
    cfg[@"transition"] = ([trans isEqualToString:@"fade"] ||
                          [trans isEqualToString:@"none"]) ? trans : @"cover";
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

// 节标题 → 部名（组名）：「民法典 · 第一编 总则」→「民法典」；无「·」则整名
static NSString *LBLawGroupOf(NSString *title) {
    if (!title.length) return @"";
    NSRange r = [title rangeOfString:@"·"];
    if (r.location == NSNotFound || r.location == 0) return title;
    return [[title substringToIndex:r.location]
            stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceCharacterSet]];
}

// 载入一个数据源：节元数据始终全部加入（设置窗口树形列表需要），
// 条目按 cfg.sources[key] 过滤——book 用 enabled/sections；
// laws 在 groups 非空时按部过滤（组内 sections 为空 = 该部全部显示）
- (void)takeSource:(NSDictionary *)data srcKey:(NSString *)key {
    NSDictionary *sources = [self.cfg[@"sources"] isKindOfClass:[NSDictionary class]]
                            ? self.cfg[@"sources"] : @{};
    NSDictionary *scfg = [sources[key] isKindOfClass:[NSDictionary class]]
                         ? sources[key] : @{};
    BOOL enabled = YES;
    if ([scfg[@"enabled"] isKindOfClass:[NSNumber class]])
        enabled = [scfg[@"enabled"] boolValue];
    NSDictionary *groups = [scfg[@"groups"] isKindOfClass:[NSDictionary class]]
                           ? scfg[@"groups"] : @{};
    NSArray *wanted = [scfg[@"sections"] isKindOfClass:[NSArray class]]
                      ? scfg[@"sections"] : @[];
    BOOL useGroups = ([key isEqualToString:@"laws"] && groups.count > 0);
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
        BOOL secEnabled = enabled;
        if (useGroups) {
            NSDictionary *g = [groups[LBLawGroupOf(sec[@"title"])]
                               isKindOfClass:[NSDictionary class]]
                              ? groups[LBLawGroupOf(sec[@"title"])] : nil;
            if (!g || ![g[@"enabled"] isKindOfClass:[NSNumber class]]
                || ![g[@"enabled"] boolValue])
                continue;
            NSArray *gw = [g[@"sections"] isKindOfClass:[NSArray class]]
                          ? g[@"sections"] : @[];
            if (gw.count && ![gw containsObject:no]) continue;
        } else {
            if (!secEnabled) continue;
            if (wanted.count && ![wanted containsObject:no]) continue;
        }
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
    double seconds = [(NSNumber *)self.cfg[@"duration_seconds"] doubleValue];
    NSTimeInterval limit = self.isPreview ? 10.0 : MAX(10.0, seconds);
    if (held >= limit) {
        // 显示顺序：shuffle=随机换（避免重复），否则顺序轮播
        NSInteger n = (NSInteger)self.entries.count;
        BOOL shuffle = ![self.cfg[@"shuffle"] isKindOfClass:[NSNumber class]]
                       || [self.cfg[@"shuffle"] boolValue];
        self.index = (shuffle && n > 1)
            ? (self.index + 1 + arc4random_uniform((u_int32_t)(n - 1))) % n
            : (self.index + 1) % n;
        NSString *trans = self.cfg[@"transition"];
        if ([trans isEqualToString:@"none"]) [self showEntryAtIndex:self.index];
        else if ([trans isEqualToString:@"fade"]) [self switchToEntryFade:self.index];
        else [self switchToEntryAnimated:self.index];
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
    // 系统设置里的小预览块只有约 143x80：文字框按百分比算高度会被裁到看不见，
    // 小尺寸下只渲染居中标题 + 描述（字号随高度自适应），其余字段不创建
    BOOL tiny = (h < 150 || w < 240);

    // 原版布局：meta/title/desc 连续排版；desc 保留 fitDescFont 自适应
    NSTextField *meta = tiny ? nil : [self LBLabelWithSize:MAX(10, h * 0.020)
                                                     color:[NSColor colorWithWhite:1.0 alpha:0.72]];
    if (!tiny) {
        [meta setFrame:NSMakeRect(w * 0.085, h * 0.62, w * 0.80, h * 0.045)];
    }
    NSTextField *title = [self LBLabelWithSize:MAX(tiny ? 9 : 14, h * (tiny ? 0.16 : 0.060))
                                         color:[NSColor colorWithWhite:1.0 alpha:0.97]];
    title.font = [NSFont fontWithName:@"PingFangSC-Semibold" size:title.font.pointSize]
                 ?: [NSFont fontWithName:@"PingFangSC-Medium" size:title.font.pointSize]
                 ?: [NSFont boldSystemFontOfSize:title.font.pointSize];
    title.lineBreakMode = NSLineBreakByClipping;  // 单行显示，字号由 fitTitleFont 自适应
    if (tiny) {
        // 标题最多两行，垂直居中
        CGFloat th = h * 0.52;
        [title setFrame:NSMakeRect(w * 0.06, (h - th) / 2 + th * 0.12, w * 0.88, th)];
        title.alignment = NSTextAlignmentCenter;
    } else {
        [title setFrame:NSMakeRect(w * 0.085, h * 0.40, w * 0.80, h * 0.20)];
    }
    NSTextField *desc = [self LBLabelWithSize:MAX(tiny ? 7 : 10, h * (tiny ? 0.085 : 0.030))
                                        color:[NSColor colorWithWhite:1.0 alpha:0.80]];
    if (tiny) {
        [desc setFrame:NSMakeRect(w * 0.06, h * 0.06, w * 0.88, h * 0.30)];
        desc.alignment = NSTextAlignmentCenter;
        desc.lineBreakMode = NSLineBreakByTruncatingTail;
    } else {
        [desc setFrame:NSMakeRect(w * 0.085, h * 0.16, w * 0.80, h * 0.24)];
    }
    NSTextField *clock = tiny ? nil : [self LBLabelWithSize:MAX(9, h * 0.020)
                                                      color:[NSColor colorWithWhite:1.0 alpha:0.55]];
    if (!tiny) {
        [clock setFrame:NSMakeRect(w * 0.085, h * 0.05, w * 0.3, h * 0.04)];
    }
    NSTextField *credit = tiny ? nil : [self LBLabelWithSize:MAX(9, h * 0.018)
                                                       color:[NSColor colorWithWhite:1.0 alpha:0.42]];
    if (!tiny) {
        credit.alignment = NSTextAlignmentRight;
        [credit setFrame:NSMakeRect(w * 0.085, h * 0.03, w * 0.80, h * 0.035)];
        [credit setStringValue:LBDateText()];
    }

    self.metaField = meta; self.titleField = title; self.descField = desc;
    self.clockField = clock; self.creditField = credit;
    [self addSubview:meta]; [self addSubview:title]; [self addSubview:desc];
    [self addSubview:clock]; [self addSubview:credit];
    self.viewsBuilt = YES;
    LBLog(@"preview views built");
}

// 标题单行自适应字号：整串测量单行宽度，超宽时逐步缩小字体（不换行、不截断）
- (void)fitTitleFont:(NSString *)title {
    NSTextField *tf = self.titleField;
    if (!tf || !title.length) return;
    CGFloat boxW = tf.frame.size.width;
    NSFont *base = tf.font;
    CGFloat s = base.pointSize;
    CGFloat minS = MAX(8.0, tf.frame.size.height * 0.12);
    while (s > minS) {
        NSFont *f = [NSFont fontWithName:base.fontName size:s] ?: [NSFont systemFontOfSize:s];
        CGFloat one = [title sizeWithAttributes:@{NSFontAttributeName: f}].width;
        if (one <= boxW) break;
        s -= 1;
    }
    s = MAX(s, minS);
    tf.font = [NSFont fontWithName:base.fontName size:s] ?: [NSFont systemFontOfSize:s];
}

// 描述文字自适应字号：从当前字号起逐步缩小，保证完整显示在 descField 固定区域内
- (void)fitDescFont:(NSString *)desc {
    NSTextField *descField = self.descField;
    if (!descField || !desc.length) return;
    CGFloat boxW = descField.frame.size.width;
    CGFloat maxH = descField.frame.size.height;
    NSFont *base = descField.font;
    CGFloat s = base.pointSize;
    while (s > 8) {
        NSFont *f = [NSFont fontWithName:base.fontName size:s] ?: [NSFont systemFontOfSize:s];
        CGRect r = [desc boundingRectWithSize:NSMakeSize(boxW, CGFLOAT_MAX)
                                      options:NSStringDrawingUsesLineFragmentOrigin |
                                              NSStringDrawingUsesFontLeading
                                   attributes:@{NSFontAttributeName: f} context:nil];
        if (r.size.height <= maxH) break;
        s -= 0.5;
    }
    s = MAX(s, 8);
    descField.font = [NSFont fontWithName:base.fontName size:s] ?: [NSFont systemFontOfSize:s];
}

- (void)showEntryAtIndex:(NSInteger)i {
    if (!self.viewsBuilt) return;
    if (!self.entries.count) {
        [self.titleField setStringValue:@"好好生活"];
        [self.descField setStringValue:@"未勾选任何内容条目，请在「屏幕保护程序选项…」中勾选"];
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
    [self fitTitleFont:e[@"title"] ?: @""];
    NSString *desc = e[@"desc"] ?: @"";  // 条文完整显示，不截断
    [self.descField setStringValue:desc];
    [self fitDescFont:desc];
    NSDateFormatter *fmt = [[NSDateFormatter alloc] init];
    [fmt setDateFormat:@"HH:mm"];
    [self.clockField setStringValue:[fmt stringFromDate:[NSDate date]]];
    [self.creditField setStringValue:LBDateText()];
    self.shownSince = [NSDate date];
    [self setNeedsDisplay:YES];
}

// 组装条目文案（动画切换与直接显示共用）
- (void)entryTextAtIndex:(NSInteger)i
                    meta:(NSMutableString **)meta title:(NSString **)title desc:(NSString **)desc {
    NSDictionary *e = self.entries[i % (NSInteger)self.entries.count];
    NSMutableString *m = [NSMutableString string];
    NSString *sec = e[@"sec"];
    if (sec.length) [m appendString:sec];
    NSString *grade = e[@"grade"];
    if ([grade isKindOfClass:[NSString class]] && grade.length && ![grade isEqualToString:@"-"])
        [m appendFormat:@"   %@ 级", grade];
    NSString *ratio = e[@"ratio"];
    if ([ratio isKindOfClass:[NSString class]] && ratio.length)
        [m appendFormat:@"   性价比 %@", ratio];
    *meta = m;
    *title = e[@"title"] ?: @"";
    *desc = e[@"desc"] ?: @"";  // 条文完整显示，不截断
}

// PPT 覆盖式切换：旧文字淡出 → 新文字从底部升起覆盖 + 淡入
- (void)switchToEntryAnimated:(NSInteger)i {
    if (!self.viewsBuilt) return;
    NSMutableString *meta; NSString *title, *desc;
    [self entryTextAtIndex:i meta:&meta title:&title desc:&desc];
    NSDateFormatter *fmt = [[NSDateFormatter alloc] init];
    [fmt setDateFormat:@"HH:mm"];
    NSString *clock = [fmt stringFromDate:[NSDate date]];
    self.shownSince = [NSDate date];  // 立即起算，避免动画期间重复触发

    NSArray *fields = @[self.metaField ?: [NSNull null], self.titleField ?: [NSNull null],
                        self.descField ?: [NSNull null], self.clockField ?: [NSNull null]];
    [NSAnimationContext beginGrouping];
    [[NSAnimationContext currentContext] setDuration:0.30];
    [[NSAnimationContext currentContext] setCompletionHandler:^{
        CGFloat drop = self.bounds.size.height * 0.95;
        NSMutableArray *finals = [NSMutableArray array];
        for (NSView *v in fields)
            if ([v isKindOfClass:[NSTextField class]])
                [finals addObject:[NSValue valueWithRect:v.frame]];
        // 新文案就位，先放到屏幕底部外（透明）
        [self.metaField setStringValue:meta];
        [self.titleField setStringValue:title];
        [self fitTitleFont:title];
        [self.descField setStringValue:desc];
        [self fitDescFont:desc];
        [self.clockField setStringValue:clock];
        [self.creditField setStringValue:LBDateText()];
        NSInteger k = 0;
        for (NSView *v in fields) {
            if (![v isKindOfClass:[NSTextField class]]) continue;
            NSRect final = [finals[k++] rectValue];
            v.frame = NSOffsetRect(final, 0, -drop);
            v.alphaValue = 0.0;
        }
        // 升起覆盖旧内容 + 淡入
        [NSAnimationContext beginGrouping];
        [[NSAnimationContext currentContext] setDuration:0.55];
        k = 0;
        for (NSView *v in fields) {
            if (![v isKindOfClass:[NSTextField class]]) continue;
            NSRect final = [finals[k++] rectValue];
            [[v animator] setFrame:final];
            [[v animator] setAlphaValue:1.0];
        }
        [NSAnimationContext endGrouping];
    }];
    for (NSView *v in fields) {
        if (![v isKindOfClass:[NSTextField class]]) continue;
        [[v animator] setAlphaValue:0.0];
    }
    [NSAnimationContext endGrouping];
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

// 淡化切换：旧文字淡出 → 新文字原位淡入（无位移）
- (void)switchToEntryFade:(NSInteger)i {
    if (!self.viewsBuilt) return;
    NSMutableString *meta; NSString *title, *desc;
    [self entryTextAtIndex:i meta:&meta title:&title desc:&desc];
    NSDateFormatter *fmt = [[NSDateFormatter alloc] init];
    [fmt setDateFormat:@"HH:mm"];
    NSString *clock = [fmt stringFromDate:[NSDate date]];
    self.shownSince = [NSDate date];  // 立即起算，避免动画期间重复触发

    NSArray *fields = @[self.metaField ?: [NSNull null], self.titleField ?: [NSNull null],
                        self.descField ?: [NSNull null], self.clockField ?: [NSNull null]];
    [NSAnimationContext beginGrouping];
    [[NSAnimationContext currentContext] setDuration:0.30];
    [[NSAnimationContext currentContext] setCompletionHandler:^{
        [self.metaField setStringValue:meta];
        [self.titleField setStringValue:title];
        [self fitTitleFont:title];
        [self.descField setStringValue:desc];
        [self fitDescFont:desc];
        [self.clockField setStringValue:clock];
        [self.creditField setStringValue:LBDateText()];
        [NSAnimationContext beginGrouping];
        [[NSAnimationContext currentContext] setDuration:0.50];
        for (NSView *v in fields)
            if ([v isKindOfClass:[NSTextField class]])
                [[v animator] setAlphaValue:1.0];
        [NSAnimationContext endGrouping];
    }];
    for (NSView *v in fields) {
        if (![v isKindOfClass:[NSTextField class]]) continue;
        [[v animator] setAlphaValue:0.0];
    }
    [NSAnimationContext endGrouping];
    [self setNeedsDisplay:YES];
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

@implementation LBFlippedView
- (BOOL)isFlipped { return YES; }
@end

@implementation SheetState

- (instancetype)initWithOwner:(LiveBetterSaverView *)owner {
    self = [super init];
    if (self) {
        self.owner = owner;
        self.cfg = owner.cfg;
        self.expanded = [NSMutableSet set];
        self.entryState = [NSMutableDictionary dictionary];
        self.masterState = [NSMutableDictionary dictionary];
        self.childState = [NSMutableDictionary dictionary];
        self.durations = @[@10, @20, @30, @60, @120, @300, @600, @1200, @1800, @3600];  // 秒
        [self buildModelAndState];
    }
    return self;
}

// 构建条目树模型（人生指南 + 各部法律并列为顶层条目）并从已保存配置初始化勾选状态
- (void)buildModelAndState {
    self.model = [NSMutableArray array];
    NSMutableArray *bookSecs = [NSMutableArray array];
    NSMutableDictionary *grouped = [NSMutableDictionary dictionary];
    NSMutableArray *order = [NSMutableArray array];
    for (NSDictionary *sec in self.owner.sections) {
        if ([sec[@"src"] isEqualToString:@"book"]) {
            [bookSecs addObject:sec];
            continue;
        }
        NSString *g = LBLawGroupOf(sec[@"title"]);
        if (!g.length) g = @"未命名";
        if (!grouped[g]) {
            grouped[g] = [NSMutableArray array];
            [order addObject:g];
        }
        [grouped[g] addObject:sec];
    }
    [self.model addObject:@{@"key": @"book", @"name": @"人生指南", @"secs": bookSecs}];
    for (NSString *g in order)
        [self.model addObject:@{@"key": g, @"name": g, @"secs": grouped[g]}];

    NSDictionary *sources = [self.cfg[@"sources"] isKindOfClass:[NSDictionary class]]
                            ? self.cfg[@"sources"] : @{};
    NSDictionary *bookSrc = [sources[@"book"] isKindOfClass:[NSDictionary class]]
                            ? sources[@"book"] : @{};
    NSDictionary *lawsSrc = [sources[@"laws"] isKindOfClass:[NSDictionary class]]
                            ? sources[@"laws"] : @{};
    NSDictionary *groups = [lawsSrc[@"groups"] isKindOfClass:[NSDictionary class]]
                           ? lawsSrc[@"groups"] : @{};
    NSArray *legacy = [lawsSrc[@"sections"] isKindOfClass:[NSArray class]]
                      ? lawsSrc[@"sections"] : @[];
    for (NSDictionary *e in self.model) {
        NSString *key = e[@"key"];
        BOOL on;
        NSArray *saved;
        if ([key isEqualToString:@"book"]) {
            on = [bookSrc[@"enabled"] isKindOfClass:[NSNumber class]]
                 ? [bookSrc[@"enabled"] boolValue] : YES;
            saved = [bookSrc[@"sections"] isKindOfClass:[NSArray class]]
                    ? bookSrc[@"sections"] : @[];
        } else {
            NSDictionary *g = [groups[key] isKindOfClass:[NSDictionary class]]
                              ? groups[key] : nil;
            on = (g && [g[@"enabled"] isKindOfClass:[NSNumber class]])
                 ? [g[@"enabled"] boolValue] : NO;
            saved = (g && [g[@"sections"] isKindOfClass:[NSArray class]])
                    ? g[@"sections"] : legacy;  // 旧扁平配置按节号精确对应到各部
        }
        self.entryState[key] = @(on);
        self.masterState[key] = @(NO);  // 全选框默认未勾选
        NSMutableDictionary *kids = [NSMutableDictionary dictionary];
        for (NSDictionary *s in e[@"secs"])
            kids[s[@"no"]] = @([saved containsObject:s[@"no"]]);
        self.childState[key] = kids;
    }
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
    lbl.stringValue = @"内容条目（勾选启用；点击名称展开章节，不勾选章节 = 全部显示）";
    [lbl setFrame:[self rectAtTop:14 left:20 width:440 height:20]];
    [c addSubview:lbl];

    // 条目树（滚动区）：yTop 40 → 400
    NSScrollView *scroll = [[NSScrollView alloc] initWithFrame:NSZeroRect];
    [scroll setFrame:[self rectAtTop:40 left:20 width:W - 40 height:360]];
    scroll.hasVerticalScroller = YES;
    scroll.borderType = NSBezelBorder;
    self.scroll = scroll;
    [self rebuildList];
    [c addSubview:scroll];

    lbl = LBLabelProxy(13);
    lbl.stringValue = @"每条显示";
    [lbl setFrame:[self rectAtTop:412 left:20 width:70 height:20]];
    [c addSubview:lbl];
    self.duration = [[NSPopUpButton alloc] initWithFrame:NSZeroRect];
    [self.duration setFrame:[self rectAtTop:410 left:90 width:100 height:26]];
    NSNumber *cur = self.cfg[@"duration_seconds"];
    for (NSNumber *d in self.durations)
        [self.duration addItemWithTitle:[self titleForSeconds:d]];
    NSInteger idx = [self.durations indexOfObject:cur];
    if (idx == NSNotFound) {
        // 旧配置只有分钟：就近匹配
        NSInteger mins = [(NSNumber *)self.cfg[@"duration_minutes"] intValue];
        NSInteger nearest = 2;
        for (NSInteger k = 0; k < (NSInteger)self.durations.count; k++)
            if ([self.durations[k] integerValue] <= MAX(10, mins * 60)) nearest = k;
        idx = nearest;
        [self.duration addItemWithTitle:[NSString stringWithFormat:@"%ld 秒",
                                         (long)MAX(10, mins * 60)]];
        self.durations = [self.durations arrayByAddingObject:@(MAX(10, mins * 60))];
    }
    [self.duration selectItemAtIndex:idx];
    [c addSubview:self.duration];

    // 显示顺序 + 切换效果下拉框
    lbl = LBLabelProxy(13);
    lbl.stringValue = @"顺序";
    [lbl setFrame:[self rectAtTop:414 left:200 width:40 height:18]];
    [c addSubview:lbl];
    self.orderPopup = [[NSPopUpButton alloc] initWithFrame:NSZeroRect];
    [self.orderPopup setFrame:[self rectAtTop:410 left:240 width:66 height:26]];
    [self.orderPopup addItemWithTitle:@"随机"];
    [self.orderPopup addItemWithTitle:@"顺序"];
    self.shuffleMode = ![self.cfg[@"shuffle"] isKindOfClass:[NSNumber class]]
                       || [self.cfg[@"shuffle"] boolValue];
    [self.orderPopup selectItemAtIndex:self.shuffleMode ? 0 : 1];
    [c addSubview:self.orderPopup];

    lbl = LBLabelProxy(13);
    lbl.stringValue = @"切换效果";
    [lbl setFrame:[self rectAtTop:414 left:312 width:60 height:18]];
    [c addSubview:lbl];
    self.transPopup = [[NSPopUpButton alloc] initWithFrame:NSZeroRect];
    [self.transPopup setFrame:[self rectAtTop:410 left:372 width:76 height:26]];
    [self.transPopup addItemWithTitle:@"覆盖"];
    [self.transPopup addItemWithTitle:@"淡化"];
    [self.transPopup addItemWithTitle:@"直接"];
    NSString *trans = self.cfg[@"transition"];
    [self.transPopup selectItemAtIndex:([trans isEqualToString:@"fade"] ? 1
                                       : [trans isEqualToString:@"none"] ? 2 : 0)];
    [c addSubview:self.transPopup];

    lbl = LBLabelProxy(13);
    lbl.stringValue = @"代理地址";
    [lbl setFrame:[self rectAtTop:442 left:20 width:70 height:20]];
    [c addSubview:lbl];
    self.proxyField = [[NSTextField alloc] initWithFrame:NSZeroRect];
    [self.proxyField setFrame:[self rectAtTop:440 left:90 width:280 height:24]];
    self.proxyField.placeholderString = @"http://127.0.0.1:7890，留空用系统代理";
    self.proxyField.stringValue = self.cfg[@"proxy"] ?: @"";
    [c addSubview:self.proxyField];

    lbl = LBLabelProxy(13);
    lbl.stringValue = @"重试";
    [lbl setFrame:[self rectAtTop:472 left:20 width:70 height:20]];
    [c addSubview:lbl];
    self.retries = [[NSPopUpButton alloc] initWithFrame:NSZeroRect];
    [self.retries setFrame:[self rectAtTop:470 left:90 width:80 height:26]];
    for (int i = 1; i <= 10; i++)
        [self.retries addItemWithTitle:[NSString stringWithFormat:@"%d", i]];
    NSInteger retries = [(NSNumber *)self.cfg[@"retries"] intValue];
    [self.retries selectItemAtIndex:MAX(0, retries - 1)];
    [c addSubview:self.retries];

    // 背景模糊（百分比 ↔ 半径：0-100% ↔ 0-60px，默认 20%）
    lbl = LBLabelProxy(13);
    lbl.stringValue = @"背景模糊";
    [lbl setFrame:[self rectAtTop:502 left:20 width:70 height:20]];
    [c addSubview:lbl];
    self.blur = [[NSSlider alloc] initWithFrame:NSZeroRect];
    [self.blur setFrame:[self rectAtTop:502 left:90 width:280 height:22]];
    self.blur.minValue = 0; self.blur.maxValue = 100;
    self.blur.continuous = YES;
    self.blur.target = self; self.blur.action = @selector(blurChanged:);
    [c addSubview:self.blur];
    self.blurPct = LBLabelProxy(12);
    [self.blurPct setFrame:[self rectAtTop:502 left:W - 70 width:50 height:20]];
    [c addSubview:self.blurPct];
    double radius = [(NSNumber *)self.cfg[@"blur_radius"] doubleValue];
    if (radius <= 0) radius = 12;
    self.blur.doubleValue = radius / 0.6;
    self.blurPct.stringValue = [NSString stringWithFormat:@"%d%%",
                                (int)lround(self.blur.doubleValue)];

    // 提示文字独占一行，避免与按钮重叠、挡住点击
    self.hintField = LBLabelProxy(11);
    self.hintField.textColor = NSColor.secondaryLabelColor;
    [self.hintField setFrame:[self rectAtTop:530 left:20 width:W - 40 height:16]];
    self.hintField.stringValue = @"";
    [c addSubview:self.hintField];

    NSButton *ok = [[NSButton alloc] initWithFrame:NSZeroRect];
    ok.title = @"保存"; ok.bezelStyle = NSBezelStyleRounded; ok.keyEquivalent = @"\r";
    [ok setFrame:[self rectAtTop:556 left:W - 92 width:72 height:30]];
    ok.target = self; ok.action = @selector(saveTapped:);
    [c addSubview:ok];
    NSButton *cancel = [[NSButton alloc] initWithFrame:NSZeroRect];
    cancel.title = @"取消"; cancel.bezelStyle = NSBezelStyleRounded;
    cancel.keyEquivalent = @"\e";
    [cancel setFrame:[self rectAtTop:556 left:W - 172 width:72 height:30]];
    cancel.target = self; cancel.action = @selector(cancelTapped:);
    [c addSubview:cancel];

    self.updateBtn = [[NSButton alloc] initWithFrame:NSZeroRect];
    self.updateBtn.title = [self updateBtnTitle];
    self.updateBtn.bezelStyle = NSBezelStyleRounded;
    [self.updateBtn setFrame:[self rectAtTop:556 left:20 width:240 height:30]];
    self.updateBtn.target = self; self.updateBtn.action = @selector(updateTapped:);
    [c addSubview:self.updateBtn];

    self.window = win;
    return win;
}

// 时长选项标题：不足 1 分钟显示秒，否则显示分钟
- (NSString *)titleForSeconds:(NSNumber *)secs {
    NSInteger s = [secs integerValue];
    if (s < 60) return [NSString stringWithFormat:@"%ld 秒", (long)s];
    return [NSString stringWithFormat:@"%ld 分钟", (long)(s / 60)];
}

// 更新按钮标题：显示数据更新时间（首次打包种子时间或最近一次更新成功时间）
- (NSString *)updateBtnTitle {
    double latest = [(NSNumber *)self.cfg[@"data_updated_at"] doubleValue];
    // 打包种子数据的时间：首次安装尚未更新过时显示打包时间
    NSString *seedPath = [LBBundle() pathForResource:@"entries" ofType:@"json"
                                        inDirectory:@"data"];
    if (seedPath) {
        NSData *sd = [NSData dataWithContentsOfFile:seedPath];
        NSDictionary *sj = [NSJSONSerialization JSONObjectWithData:sd options:0 error:nil];
        double st = [(NSNumber *)sj[@"updated"] doubleValue];
        if (st > latest) latest = st;
    }
    for (NSDictionary *c in @[[self.owner loadDataSource], [self.owner loadLawsSource]]) {
        double t = [c[@"updated"] isKindOfClass:[NSNumber class]]
                   ? [c[@"updated"] doubleValue] : 0;
        if (t > latest) latest = t;
    }
    if (latest <= 0) return @"立即更新数据";
    NSDateFormatter *fmt = [[NSDateFormatter alloc] init];
    fmt.dateFormat = @"MM-dd HH:mm";
    return [NSString stringWithFormat:@"立即更新数据（%@）",
            [fmt stringFromDate:[NSDate dateWithTimeIntervalSince1970:latest]]];
}

// 重建条目树列表：顶层条目行（启用勾选框 + 名称按钮展开/收起）+ 展开的章节区
- (void)rebuildList {
    // 保持滚动位置：展开/收起只在条目下方增删行，上方内容不变，绝对偏移依然有效
    NSPoint oldOrigin = [[self.scroll contentView] bounds].origin;
    for (NSView *v in self.scroll.documentView.subviews)
        [v removeFromSuperview];
    CGFloat W = SHEET_W, ROW = 24;
    NSInteger nRows = (NSInteger)self.model.count;
    for (NSDictionary *e in self.model)
        if ([self.expanded containsObject:e[@"key"]])
            nRows += 1 + (NSInteger)((NSArray *)e[@"secs"]).count;
    LBFlippedView *list = [[LBFlippedView alloc]
        initWithFrame:NSMakeRect(0, 0, W - 56, MAX(26, nRows * ROW + 8))];
    self.nameBtns = [NSMapTable strongToStrongObjectsMapTable];
    self.entryBtns = [NSMapTable strongToStrongObjectsMapTable];
    self.masterBtns = [NSMapTable strongToStrongObjectsMapTable];
    self.childBtns = [NSMapTable strongToStrongObjectsMapTable];
    CGFloat y = 6;
    for (NSDictionary *e in self.model) {
        NSString *key = e[@"key"];
        NSArray *secs = e[@"secs"];
        unsigned long cnt = 0;
        for (NSDictionary *s in secs)
            cnt += [(NSNumber *)s[@"count"] unsignedLongValue];
        // 条目行：启用勾选框（与章节勾选相互独立）+ 名称按钮（点击展开/收起）
        NSButton *cb = [[NSButton alloc] initWithFrame:NSZeroRect];
        cb.title = @"";
        cb.buttonType = NSButtonTypeSwitch; cb.bezelStyle = NSBezelStyleRounded;
        cb.target = self; cb.action = @selector(entryToggled:);
        [cb setFrame:NSMakeRect(4, y, 20, ROW)];
        cb.state = [self.entryState[key] boolValue]
                   ? NSControlStateValueOn : NSControlStateValueOff;
        [list addSubview:cb];
        [self.entryBtns setObject:key forKey:cb];
        NSButton *nb = [[NSButton alloc] initWithFrame:NSZeroRect];
        nb.title = [NSString stringWithFormat:@"%@ %@（%lu 条）",
                    [self.expanded containsObject:key] ? @"▾" : @"▸",
                    e[@"name"], cnt];
        nb.bordered = NO;
        nb.alignment = NSTextAlignmentLeft;
        nb.target = self; nb.action = @selector(nameTapped:);
        [nb setFrame:NSMakeRect(28, y, W - 90, ROW)];
        [list addSubview:nb];
        [self.nameBtns setObject:key forKey:nb];
        y += ROW;
        if (![self.expanded containsObject:key]) continue;
        // 章节区：全选/全不选勾选框（勾上 = 全选，取消 = 全不选）
        NSButton *mb = [[NSButton alloc] initWithFrame:NSZeroRect];
        mb.title = @"全选";
        mb.buttonType = NSButtonTypeSwitch; mb.bezelStyle = NSBezelStyleRounded;
        mb.target = self; mb.action = @selector(masterToggled:);
        [mb setFrame:NSMakeRect(46, y, W - 130, ROW)];
        mb.state = [self.masterState[key] boolValue]
                   ? NSControlStateValueOn : NSControlStateValueOff;
        [list addSubview:mb];
        [self.masterBtns setObject:key forKey:mb];
        y += ROW;
        for (NSDictionary *s in secs) {
            NSButton *ccb = [[NSButton alloc] initWithFrame:NSZeroRect];
            ccb.buttonType = NSButtonTypeSwitch; ccb.bezelStyle = NSBezelStyleRounded;
            ccb.title = [NSString stringWithFormat:@"%@（%lu 条）",
                         s[@"title"],
                         (unsigned long)[(NSNumber *)s[@"count"] unsignedLongValue]];
            ccb.target = self; ccb.action = @selector(childToggled:);
            [ccb setFrame:NSMakeRect(64, y, W - 120, ROW)];
            ccb.state = [self.childState[key][s[@"no"]] boolValue]
                        ? NSControlStateValueOn : NSControlStateValueOff;
            [list addSubview:ccb];
            [self.childBtns setObject:@{@"key": key, @"no": s[@"no"]} forKey:ccb];
            y += ROW;
        }
    }
    self.scroll.documentView = list;
    CGFloat maxY = MAX(0, list.bounds.size.height - self.scroll.contentSize.height);
    [[self.scroll contentView] scrollToPoint:
        NSMakePoint(0, MIN(MAX(0, oldOrigin.y), maxY))];  // 恢复滚动位置
}

- (void)entryToggled:(NSButton *)btn {
    NSString *key = [self.entryBtns objectForKey:btn];
    if (key) {
        self.entryState[key] = @(btn.state == NSControlStateValueOn);
        [self saveSourcesNow];  // 勾选状态实时保存
    }
}

- (void)nameTapped:(NSButton *)btn {
    // 点击条目名称：展开/收起章节编辑区（勾选状态原样保留）
    NSString *key = [self.nameBtns objectForKey:btn];
    if (!key) return;
    if ([self.expanded containsObject:key]) [self.expanded removeObject:key];
    else [self.expanded addObject:key];
    [self rebuildList];
}

- (void)masterToggled:(NSButton *)mb {
    NSString *key = [self.masterBtns objectForKey:mb];
    if (!key) return;
    BOOL on = (mb.state == NSControlStateValueOn);
    self.masterState[key] = @(on);
    NSMutableDictionary *kids = self.childState[key];
    // 注意：ObjC 字典枚举中赋值会抛「mutated while being enumerated」崩溃，先拷贝键
    for (NSNumber *no in [kids allKeys])
        kids[no] = @(on);
    for (NSButton *b in self.childBtns) {
        NSDictionary *t = [self.childBtns objectForKey:b];
        if ([t[@"key"] isEqualToString:key])
            b.state = on ? NSControlStateValueOn : NSControlStateValueOff;
    }
    [self saveSourcesNow];  // 勾选状态实时保存
}

- (void)childToggled:(NSButton *)btn {
    NSDictionary *t = [self.childBtns objectForKey:btn];
    if (!t) return;
    NSMutableDictionary *kids = self.childState[t[@"key"]];
    kids[t[@"no"]] = @(btn.state == NSControlStateValueOn);
    [self saveSourcesNow];  // 勾选状态实时保存
}

// 从条目树状态生成 sources 配置（保存与实时保存共用）
- (NSDictionary *)sourcesFromState {
    NSMutableArray *bookSecs = [NSMutableArray array];
    NSMutableDictionary *groups = [NSMutableDictionary dictionary];
    BOOL anyLaw = NO;
    for (NSDictionary *e in self.model) {
        NSString *key = e[@"key"];
        NSMutableDictionary *kids = self.childState[key];
        NSMutableArray *sel = [NSMutableArray array];
        for (NSNumber *no in kids)
            if ([kids[no] boolValue]) [sel addObject:no];
        if ([key isEqualToString:@"book"]) {
            bookSecs = sel;
        } else {
            groups[key] = @{@"enabled": self.entryState[key] ?: @(NO),
                            @"sections": sel};
            if ([self.entryState[key] boolValue]) anyLaw = YES;
        }
    }
    return @{@"book": @{@"enabled": self.entryState[@"book"] ?: @(NO),
                        @"sections": bookSecs},
             @"laws": @{@"enabled": @(anyLaw), @"sections": @[], @"groups": groups}};
}

// 勾选状态实时保存：只写 sources，不打扰面板上其余未保存的设置
- (void)saveSourcesNow {
    NSMutableDictionary *cfg = [LBReadConfigLatest() ?: @{} mutableCopy];
    cfg[@"sources"] = [self sourcesFromState];
    cfg[@"sections"] = cfg[@"sources"][@"book"][@"sections"];  // 兼容旧字段
    BOOL ok = LBWriteJSON(cfg, LBConfigPath());
    if (!ok) ok = LBWriteJSON(cfg, LBContainerConfigPath());
    LBLog(@"sources saved realtime (ok=%d)", ok);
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
    cfg[@"duration_seconds"] = self.durations[self.duration.indexOfSelectedItem];
    cfg[@"duration_minutes"] = @(MAX(1, [(NSNumber *)cfg[@"duration_seconds"] intValue] / 60));  // 兼容旧字段
    cfg[@"proxy"] = self.proxyField.stringValue;
    cfg[@"retries"] = @(self.retries.indexOfSelectedItem + 1);
    cfg[@"blur_radius"] = @(MAX(0, (int)lround(self.blur.doubleValue * 0.6)));
    cfg[@"shuffle"] = @(self.orderPopup.indexOfSelectedItem == 0);
    NSInteger tsel = self.transPopup.indexOfSelectedItem;
    cfg[@"transition"] = (tsel == 1) ? @"fade" : (tsel == 2) ? @"none" : @"cover";
    // 条目树 → sources：章节勾选无条件保存（条目不勾选也保留上次编辑状态）
    NSDictionary *sources = [self sourcesFromState];
    cfg[@"sources"] = sources;
    cfg[@"sections"] = sources[@"book"][@"sections"];  // 兼容旧字段（只存人生指南的大类）
    // 沙箱里真实主目录写不进（静默失败），回退容器路径
    BOOL ok = LBWriteJSON(cfg, LBConfigPath());
    NSString *where = @"real-home";
    if (!ok) {
        ok = LBWriteJSON(cfg, LBContainerConfigPath());
        where = @"container";
    }
    LBLog(@"config saved=%d at %@ sources=%@", ok, where, cfg[@"sources"]);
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
