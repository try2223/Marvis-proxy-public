/* 出票小工具：直接 dlopen libqimei_patched.so，调 UKInstance* 拿 uskey。
 *
 * 用法：  mint_uk <bus_info> [openid] [guid]
 * 输出：  JSON 一行 {"ok":true,"uskey":"...","chars":332,"bytes":248,"magic":"0820d50c2111"}
 *
 * 为什么要 C 而不是 python：qemu-user 下跑一个 aarch64 的静态小 ELF 只要 libc，
 * 跑 aarch64 python3 要拖一整份 rootfs + 标准库。出票本身是纯 dlopen+调用。
 *
 * 编译（aarch64 glibc，和 libqimei.so 同架构）：
 *   gcc -O2 -o mint_uk mint_uk.c -ldl
 * x86_64 上交叉编译：
 *   aarch64-linux-gnu-gcc -O2 -o mint_uk.aarch64 mint_uk.c -ldl
 *
 * 前置：同目录的垫片（libc.so/libm.so/libdl.so/libandroid.so）与 libqimei_patched.so，
 *       LD_LIBRARY_PATH 指向该目录（或用 -L rootfs 让 qemu 解析 libc）。
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdio.h>
#include <string.h>
#include <stdlib.h>

#define APP_KEY "0WIN06Y06DKV1IUQ"
#define APP_VER "1.60.3400.35"
#define BUSID   "marvis"

static const char *PRELOAD[] = {"libc.so", "libm.so", "libdl.so", "libandroid.so"};

static void decrypt_magic(const char *b64, char *out, size_t n) {
    /* 只解前 8 个 base64 字符 -> 前 6 字节（魔数），够比对了 */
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

int main(int argc, char **argv) {
    int i;
    void *h;
    if (argc < 2) { printf("{\"ok\":false,\"error\":\"usage: mint_uk <bus_info> [openid] [guid]\"}\n"); return 2; }

    for (i = 0; i < 4; i++) {
        char p[512];
        snprintf(p, sizeof(p), "./%s", PRELOAD[i]);
        dlopen(p, RTLD_NOW | RTLD_GLOBAL);   /* 认领 DT_NEEDED 的 soname；失败不致命 */
    }

    h = dlopen("./libqimei_patched.so", RTLD_NOW | RTLD_GLOBAL);
    if (!h) h = dlopen("libqimei.so", RTLD_NOW | RTLD_GLOBAL);
    if (!h) { printf("{\"ok\":false,\"error\":\"dlopen: %s\"}\n", dlerror()); return 3; }

    void *(*p_get_default)(void) = dlsym(h, "UKInstanceGetDefault");
    int   (*p_init)(void *, const char *, const char *) = dlsym(h, "UKInstanceInit");
    const char *(*p_get)(void *, const char *, const char *, const char *) = dlsym(h, "UKInstanceGetUSkey");
    if (!p_get_default || !p_init || !p_get) {
        printf("{\"ok\":false,\"error\":\"dlsym: 缺 UKInstance* 符号\"}\n"); return 4;
    }

    void *ctx = p_get_default();
    p_init(ctx, APP_KEY, APP_VER);
    const char *t = p_get(ctx, BUSID, argv[1], "");
    if (!t || !*t) { printf("{\"ok\":false,\"error\":\"出票为空\"}\n"); return 5; }

    char magic[16];
    decrypt_magic(t, magic, sizeof(magic));
    printf("{\"ok\":true,\"uskey\":\"%s\",\"chars\":%d,\"bytes\":%d,\"magic\":\"%s\"}\n",
           t, (int)strlen(t), (int)(strlen(t) * 3 / 4), magic);
    return 0;
}
