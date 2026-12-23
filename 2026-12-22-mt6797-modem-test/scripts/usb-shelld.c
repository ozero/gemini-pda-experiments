/* SPDX-License-Identifier: MIT
 * Tiny TCP shell daemon for the Gemini USB-DATA gadget link.
 * Listens only on the specified address (normally 10.15.19.82:2323) and
 * attaches a root busybox shell to each accepted connection.
 */
#include <arpa/inet.h>
#include <errno.h>
#include <netinet/in.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

static volatile sig_atomic_t stopping;

static void stop_handler(int signo)
{
	(void)signo;
	stopping = 1;
}

int main(int argc, char **argv)
{
	const char *ip = argc > 1 ? argv[1] : "10.15.19.82";
	int port = argc > 2 ? atoi(argv[2]) : 2323;
	struct sockaddr_in address;
	int listener;
	int one = 1;

	if (port <= 0 || port > 65535) {
		fprintf(stderr, "usage: %s IP PORT\n", argv[0]);
		return 2;
	}
	memset(&address, 0, sizeof(address));
	address.sin_family = AF_INET;
	address.sin_port = htons((uint16_t)port);
	if (inet_pton(AF_INET, ip, &address.sin_addr) != 1) {
		fprintf(stderr, "invalid IPv4 address: %s\n", ip);
		return 2;
	}
	listener = socket(AF_INET, SOCK_STREAM | SOCK_CLOEXEC, 0);
	if (listener < 0) {
		perror("socket");
		return 1;
	}
	setsockopt(listener, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
	if (bind(listener, (struct sockaddr *)&address, sizeof(address)) < 0) {
		perror("bind");
		close(listener);
		return 1;
	}
	if (listen(listener, 4) < 0) {
		perror("listen");
		close(listener);
		return 1;
	}
	signal(SIGCHLD, SIG_IGN);
	signal(SIGTERM, stop_handler);
	signal(SIGINT, stop_handler);
	printf("usb-shelld: listening on %s:%d\n", ip, port);
	fflush(stdout);
	while (!stopping) {
		int fd = accept(listener, NULL, NULL);
		pid_t child;

		if (fd < 0) {
			if (errno == EINTR)
				continue;
			perror("accept");
			sleep(1);
			continue;
		}
		child = fork();
		if (child == 0) {
			close(listener);
			dup2(fd, STDIN_FILENO);
			dup2(fd, STDOUT_FILENO);
			dup2(fd, STDERR_FILENO);
			if (fd > STDERR_FILENO)
				close(fd);
			setenv("PATH", "/bin", 1);
			setenv("HOME", "/root", 1);
			setenv("TERM", "dumb", 1);
			setenv("PS1", "gemini-usb# ", 1);
			execl("/bin/sh", "sh", "-i", (char *)NULL);
			_exit(127);
		}
		if (child < 0)
			perror("fork");
		close(fd);
	}
	close(listener);
	return 0;
}
