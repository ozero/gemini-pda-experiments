/* SPDX-License-Identifier: MIT
 * LD_PRELOAD test double for /dev/mt6797-md1-fs-provider.
 * Validates MT6797_MD1_FS_REGISTER_RAM_ROOTS arguments and logs the three
 * tmpfs roots without touching any real device or kernel interface.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/statfs.h>
#include <sys/vfs.h>
#include <unistd.h>

#define IOCTL_REGISTER_RAM_ROOTS 0x40184df3UL
#define TMPFS_MAGIC 0x01021994
#define PROVIDER_LIMIT_BYTES (64ULL * 1024 * 1024)
#define PROVIDER_LIMIT_INODES 4096ULL

struct ram_roots {
	uint32_t version;
	int32_t fd[3];
	uint32_t flags;
	uint32_t reserved;
};

static void log_line(const char *line)
{
	const char *path = getenv("MD1_FAKE_PROVIDER_LOG");
	int fd;

	if (!path || !*path)
		return;
	fd = open(path, O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0600);
	if (fd < 0)
		return;
	dprintf(fd, "%s\n", line);
	close(fd);
}

int ioctl(int fd, unsigned long request, ...)
{
	static int (*real_ioctl)(int, unsigned long, ...);
	va_list ap;
	void *arg;
	struct ram_roots roots;
	struct stat st[3];
	struct statfs fs[3];
	char paths[3][512];
	char line[4096];
	int i, ret;
	size_t offset;

	va_start(ap, request);
	arg = va_arg(ap, void *);
	va_end(ap);
	if (!real_ioctl)
		real_ioctl = dlsym(RTLD_NEXT, "ioctl");
	if (request != IOCTL_REGISTER_RAM_ROOTS)
		return real_ioctl(fd, request, arg);

	memcpy(&roots, arg, sizeof(roots));
	if (roots.version != 1 || roots.flags != 0 || roots.reserved != 0) {
		log_line("register_ram_roots refused=header");
		errno = EINVAL;
		return -1;
	}
	offset = (size_t)snprintf(line, sizeof(line),
				  "register_ram_roots version=1");
	for (i = 0; i < 3; i++) {
		char link_path[64];
		ssize_t n;

		if (fstat(roots.fd[i], &st[i]) != 0 || !S_ISDIR(st[i].st_mode)) {
			log_line("register_ram_roots refused=fd-not-directory");
			errno = EBADF;
			return -1;
		}
		if (fstatfs(roots.fd[i], &fs[i]) != 0 ||
		    fs[i].f_type != TMPFS_MAGIC) {
			log_line("register_ram_roots refused=not-tmpfs");
			errno = EINVAL;
			return -1;
		}
		if (fs[i].f_blocks == 0 || fs[i].f_bsize <= 0 ||
		    (unsigned long long)fs[i].f_blocks *
				    (unsigned long long)fs[i].f_bsize >
			    PROVIDER_LIMIT_BYTES ||
		    fs[i].f_files == 0 ||
		    (unsigned long long)fs[i].f_files >
			    PROVIDER_LIMIT_INODES) {
			log_line("register_ram_roots refused=limits");
			errno = EFBIG;
			return -1;
		}
		snprintf(link_path, sizeof(link_path), "/proc/self/fd/%d",
			 roots.fd[i]);
		n = readlink(link_path, paths[i], sizeof(paths[i]) - 1);
		if (n < 0)
			return -1;
		paths[i][n] = '\0';
		offset += (size_t)snprintf(line + offset, sizeof(line) - offset,
					   " fd%d=%s bytes_limit=%llu inodes_limit=%llu dev=%llu",
					   i, paths[i],
					   (unsigned long long)fs[i].f_blocks *
						   (unsigned long long)fs[i].f_bsize,
					   (unsigned long long)fs[i].f_files,
					   (unsigned long long)st[i].st_dev);
	}
	if (st[0].st_dev == st[1].st_dev || st[0].st_dev == st[2].st_dev ||
	    st[1].st_dev == st[2].st_dev) {
		log_line("register_ram_roots refused=shared-superblock");
		errno = EXDEV;
		return -1;
	}
	snprintf(line + offset, sizeof(line) - offset,
		 " distinct_superblocks=yes accepted=yes");
	log_line(line);
	ret = 0;
	return ret;
}
