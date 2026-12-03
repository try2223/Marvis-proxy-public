/* 出票小工具（qemu 通道）：用「假 JNIEnv + Java 层真实入口 uk()」出票。
 *
 * 用法：  mint_uk <bus_info> [qimei36] [guid]
 * 输出：  JSON 一行 {"ok":true,"uskey":"…","chars":332,"bytes":248,"magic":"…"}
 *
 * 为什么不再用 UKInstance* 那套：
 *   UKInstanceInit/UKInstanceGetUSkey 是 SDK 封装层，设备指纹 qimei36 由它自己
 *   在进程环境里「猜」出来（qemu 里就是垫片伪造的 vivo 参数，与 config.json 里的
 *   账号指纹无关），上游据此判 4100404。真入口是 Java 层注册的 native
 *   uk(appkey, qimei36, guid, busid, bus_info)，qimei36 由调用方给。
 *   调用方式和 cap/uskey_local.py 完全一致，只是搬进 C，省掉 rootfs 里的 python3。
 *
 * 编译（x86_64 上交叉编）：
 *   aarch64-linux-gnu-gcc -O2 -o mint_uk mint_uk.c -ldl
 * 就地编（aarch64 宿主）：
 *   gcc -O2 -o mint_uk mint_uk.c -ldl
 *
 * 前置：同目录的垫片（libc.so/libm.so/libdl.so/libandroid.so）、libqimei_patched.so、
 *       libjni_stub.so；跑的时候 LD_LIBRARY_PATH 或 -L rootfs 能解析 libc。
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdio.h>
#include <string.h>
#include <stdlib.h>

#define APP_KEY   "0WIN06Y06DKV1IUQ"
#define APP_VER   "1.60.3400.35"
#define BUSID     "marvis"
#define UK_FN_RVA 0xEF454UL   /* Java 层 uk(5×String) 在 libqimei 里的偏移 */

static const char *PRELOAD[] = {"libc.so", "libm.so", "libdl.so", "libandroid.so"};

/* 从 /proc/self/maps 里取 .so 的加载基址（uk 是未导出符号，只能按 RVA 调） */
static unsigned long base_addr(const char *needle) {
    FILE *f = fopen("/proc/self/maps", "r");
    char line[4096];
    unsigned long base = 0;
    if (!f) return 0;
    while (fgets(line, sizeof(line), f)) {
        if (strstr(line, needle)) { base = strtoul(line, NULL, 16); break; }
    }
    fclose(f);
    return base;
}

/* 只解前 8 个 base64 字符 -> 前 6 字节，够比对魔数 */
static void decrypt_magic(const char *b64, char *out, size_t n) {
    static const char *T = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    unsigned char buf[6];
    unsigned long acc = 0;
    int bits = 0, o = 0, i;
    out[0] = 0;
    if (!b64) return;
    for (i = 0; b64[i] && o < 6; i++) {
        const char *p = strchr(T, b64[i]);
        if (!p) break;
        acc = (acc << 6) | (unsigned long)(p - T);
        bits += 6;
        while (bits >= 8 && o < 6) {
            bits -= 8;
            buf[o++] = (unsigned char)((acc >> bits) & 0xFF);
        }
    }
    for (i = 0; i < o && (size_t)(i * 2 + 2) < n; i++) sprintf(out + i * 2, "%02x", buf[i]);
}

static void die(int code, const char *msg) {
    printf("{\"ok\":false,\"error\":\"%s\"}\n", msg ? msg : "");
    exit(code);
}

int main(int argc, char **argv) {
    int i;
    void *h, *s;

    if (argc < 2) {
        printf("{\"ok\":false,\"error\":\"usage: mint_uk <bus_info> [qimei36] [guid]\"}\n");
        return 2;
    }

    const char *bus  = argv[1];
    const char *q36  = (argc > 2) ? argv[2] : "";
    const char *guid = (argc > 3) ? argv[3] : "";

    if (!*q36) {
        q36 = getenv("MARVIS_QIMEI36");
        if (!q36) q36 = "";
    }
    if (!*bus) die(2, "bus_info 为空");
    if (!*q36) die(2, "缺 qimei36（argv[2] 或 MARVIS_QIMEI36）");

    for (i = 0; i < 4; i++) {
        char p[512];
        snprintf(p, sizeof(p), "./%s", PRELOAD[i]);
        dlopen(p, RTLD_NOW | RTLD_GLOBAL);   /* 认领 DT_NEEDED 的 soname；失败不致命 */
    }

    h = dlopen("./libqimei_patched.so", RTLD_NOW | RTLD_GLOBAL);
    if (!h) h = dlopen("libqimei.so", RTLD_NOW | RTLD_GLOBAL);
    if (!h) die(3, "dlopen libqimei 失败");

    s = dlopen("./libjni_stub.so", RTLD_NOW | RTLD_GLOBAL);
    if (!s) die(4, "dlopen libjni_stub.so 失败");

    void *(*make_env2)(void) = dlsym(s, "make_env2");
    void *(*call_uk)(void *, void *, const char *, const char *, const char *,
                     const char *, const char *) = dlsym(s, "call_uk");
    const char *(*get_last)(void) = dlsym(s, "get_last");
    if (!make_env2 || !call_uk || !get_last) die(5, "dlsym: libjni_stub 缺 make_env2/call_uk/get_last");

    unsigned long base = base_addr("libqimei_patched.so");
    if (!base) base = base_addr("libqimei.so");
    if (!base) die(6, "取不到 libqimei 加载基址（/proc/self/maps 里没有）");

    void *env = make_env2();
    if (!env) die(7, "make_env2 返回空");

    /* uk(appkey, qimei36, guid, busid, bus_info) —— 顺序不能变 */
    call_uk((void *)(base + UK_FN_RVA), env, APP_KEY, q36, guid, BUSID, bus);

    const char *t = get_last();
    if (!t || !*t) die(8, "出票为空");

    char magic[16];
    decrypt_magic(t, magic, sizeof(magic));
    printf("{\"ok\":true,\"uskey\":\"%s\",\"chars\":%d,\"bytes\":%d,\"magic\":\"%s\"}\n",
           t, (int)strlen(t), (int)(strlen(t) * 3 / 4), magic);
    return 0;
}
