// Sends one file into a folder by its MTP object ID (works around libmtp path lookup on Garmin).
#include <libmtp.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
int main(int argc, char **argv) {
  if (argc != 4) { fprintf(stderr, "usage: ciqsend <local> <remote name> <parent id>\n"); return 2; }
  struct stat st; if (stat(argv[1], &st)) { perror(argv[1]); return 1; }
  LIBMTP_Init();
  LIBMTP_mtpdevice_t *dev = LIBMTP_Get_First_Device();
  if (!dev) { fprintf(stderr, "no device\n"); return 1; }
  LIBMTP_file_t *f = LIBMTP_new_file_t();
  f->filename = strdup(argv[2]);
  f->filesize = st.st_size;
  f->filetype = LIBMTP_FILETYPE_UNKNOWN;
  f->parent_id = (uint32_t)strtoul(argv[3], NULL, 10);
  f->storage_id = dev->storage->id;
  int r = LIBMTP_Send_File_From_File(dev, argv[1], f, NULL, NULL);
  if (r) LIBMTP_Dump_Errorstack(dev); else printf("sent, object id %u\n", f->item_id);
  LIBMTP_destroy_file_t(f); LIBMTP_Release_Device(dev);
  return r ? 1 : 0;
}
