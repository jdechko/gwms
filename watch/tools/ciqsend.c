// Sends one file into a folder by its MTP object ID (works around libmtp path lookup on Garmin).
#include <errno.h>
#include <libmtp.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

int main(int argc, char **argv) {
  if (argc != 4) { fprintf(stderr, "usage: ciqsend <local> <remote name> <parent id>\n"); return 2; }
  struct stat st;
  if (stat(argv[1], &st)) { perror(argv[1]); return 1; }
  if (!S_ISREG(st.st_mode)) { fprintf(stderr, "%s: not a regular file\n", argv[1]); return 1; }
  errno = 0;
  char *end = NULL;
  unsigned long parent = strtoul(argv[3], &end, 10);
  if (argv[3][0] == '\0' || *end != '\0' || errno != 0 || parent > UINT32_MAX) {
    fprintf(stderr, "invalid parent id: %s\n", argv[3]);
    return 2;
  }
  LIBMTP_Init();
  LIBMTP_mtpdevice_t *dev = LIBMTP_Get_First_Device();
  if (!dev) { fprintf(stderr, "no device\n"); return 1; }
  if (!dev->storage) {
    fprintf(stderr, "device has no available storage\n");
    LIBMTP_Release_Device(dev);
    return 1;
  }
  LIBMTP_file_t *f = LIBMTP_new_file_t();
  if (!f) {
    fprintf(stderr, "out of memory\n");
    LIBMTP_Release_Device(dev);
    return 1;
  }
  f->filename = strdup(argv[2]);
  if (!f->filename) {
    fprintf(stderr, "out of memory\n");
    LIBMTP_destroy_file_t(f);
    LIBMTP_Release_Device(dev);
    return 1;
  }
  f->filesize = (uint64_t)st.st_size;
  f->filetype = LIBMTP_FILETYPE_UNKNOWN;
  f->parent_id = (uint32_t)parent;
  f->storage_id = dev->storage->id;
  int r = LIBMTP_Send_File_From_File(dev, argv[1], f, NULL, NULL);
  if (r) LIBMTP_Dump_Errorstack(dev); else printf("sent, object id %u\n", f->item_id);
  LIBMTP_destroy_file_t(f);
  LIBMTP_Release_Device(dev);
  return r ? 1 : 0;
}
