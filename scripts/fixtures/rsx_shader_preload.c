/* The files of the shader cache in memory (rsx_shader_disk_preload). Authored
 * shaders only. The table is small here, so that several keys share a place. */
#include <windows.h>
#include <d3dcompiler.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define RSX_SHADER_DISK_IMAGES 8u
/* The test acts in the moment after the preload read a file and before it
 * enters it: there it holds no lock. */
static void (*after_read)(void);
static void release_shared(SRWLOCK* lock){(ReleaseSRWLockShared)(lock);if(after_read){void(*act)(void)=after_read;after_read=NULL;act();}}
#define ReleaseSRWLockShared(lock) release_shared(lock)
#include "rsx_shader_disk_cache.h"
#define CHECK(x) do{checks++;if(!(x)){fprintf(stderr,"FAIL line=%d %s\n",__LINE__,#x);exit(1);}}while(0)
#define KEYS 6
static unsigned checks;
static rsx_shader_disk_cache cache;
static wchar_t directory[1024];
static unsigned char compiler[32];
static char sources[KEYS+6][96];
static rsx_shader_key keys[KEYS+6];
static ID3DBlob* blobs[KEYS+6];
static const unsigned char* hash_of(const rsx_shader_key* key)
{
 static unsigned char hash[32];unsigned char* encoded=NULL;size_t size;
 CHECK(rsx_shader_disk_key(&cache,key,&encoded,&size,hash));free(encoded);return hash;
}
static void file_of(const rsx_shader_key* key,wchar_t path[1200]){CHECK(rsx_shader_disk_path(&cache,hash_of(key),path));}
static unsigned place(const rsx_shader_key* key){return rsx_disk_u32(hash_of(key))&(2u*RSX_SHADER_DISK_IMAGES-1u);}
/* 1 when the cache gives the bytes that belong to key i. */
static int loads(unsigned i,unsigned blob)
{
 void* data=NULL;size_t bytes=0;if(!rsx_shader_disk_load(&cache,&keys[i],&data,&bytes))return 0;
 const int same=bytes==blobs[blob]->lpVtbl->GetBufferSize(blobs[blob]) && !memcmp(data,blobs[blob]->lpVtbl->GetBufferPointer(blobs[blob]),bytes);
 free(data);CHECK(same);return 1;
}
static int store(unsigned i,unsigned blob)
{ return rsx_shader_disk_store(&cache,&keys[i],blobs[blob]->lpVtbl->GetBufferPointer(blobs[blob]),blobs[blob]->lpVtbl->GetBufferSize(blobs[blob])); }
/* 1 when memory gives program i by the SHA-256 of its bytes. */
static int payload(unsigned i)
{
 unsigned char digest[32];void* data=NULL;size_t bytes=0;const size_t size=blobs[i]->lpVtbl->GetBufferSize(blobs[i]);
 const void* code=blobs[i]->lpVtbl->GetBufferPointer(blobs[i]);CHECK(rsx_shader_digest(code,size,digest));
 if(!rsx_shader_disk_payload(&cache,digest,&data,&bytes))return 0;
 CHECK(bytes==size && !memcmp(data,code,size));free(data);return 1;
}
/* An empty folder and a new cache on it. */
static void start(void)
{
 wchar_t path[1200];WIN32_FIND_DATAW found;_snwprintf(path,1200,L"%ls\\*.bin",directory);HANDLE search=FindFirstFileW(path,&found);
 if(search!=INVALID_HANDLE_VALUE){
  do {if(!(found.dwFileAttributes&FILE_ATTRIBUTE_DIRECTORY)){_snwprintf(path,1200,L"%ls\\%ls",directory,found.cFileName);CHECK(DeleteFileW(path));}} while(FindNextFileW(search,&found));
  FindClose(search);
 }
 for(unsigned i=0;cache.images && i<2u*RSX_SHADER_DISK_IMAGES;i++)free(cache.images[i].bytes);
 free(cache.images);CHECK(rsx_shader_disk_init(&cache,directory,compiler));CHECK(!cache.images);
}
static void copy_file(const wchar_t* from,const wchar_t* name,long at,const void* bytes,size_t count)
{
 wchar_t path[1200];_snwprintf(path,1200,L"%ls\\%ls",directory,name);CHECK(CopyFileW(from,path,FALSE));
 if(count){FILE* f=_wfopen(path,L"r+b");CHECK(f!=NULL);CHECK(!fseek(f,at,SEEK_SET));CHECK(fwrite(bytes,1,count,f)==count);CHECK(!fclose(f));}
}
static void remove_first(void){rsx_shader_disk_remove(&cache,&keys[0]);}
static void store_first(void){CHECK(store(0,1));}
static volatile LONG stop_loads,failed_loads,done_loads;
static DWORD WINAPI reader(LPVOID unused)
{
 (void)unused;
 while(!stop_loads){void* data=NULL;size_t bytes=0;
  for(unsigned i=0;i<KEYS;i++){if(rsx_shader_disk_load(&cache,&keys[i],&data,&bytes))free(data);else InterlockedIncrement(&failed_loads);InterlockedIncrement(&done_loads);}}
 return 0;
}
int main(int argc,char** argv)
{
 CHECK(argc==2);CHECK(MultiByteToWideChar(CP_UTF8,0,argv[1],-1,directory,1024)>0);
 CHECK(!rsx_shader_disk_preload(&cache));                       /* no cache: nothing to read */
 CHECK(rsx_shader_disk_export_id(D3DCOMPILER_DLL_W,"D3DCompile",compiler));start();
 for(unsigned i=0;i<KEYS+6;i++){
  ID3DBlob* error=NULL;char text[96];snprintf(text,96,"float4 main():SV_TARGET{return float4(%u,0,0,1);}",i);
  CHECK(SUCCEEDED(D3DCompile(text,strlen(text),"authored",NULL,NULL,"main","ps_5_0",0,0,&blobs[i],&error)) && blobs[i]);
  if(error)error->lpVtbl->Release(error);
  /* Keys 0, 1 and 2 share a place of the table. The number at the end of the source makes the hash. */
  for(unsigned n=0;;n++){
   snprintf(sources[i],96,"float4 main():SV_TARGET{return float4(%2u,0,0,1);}//%06u",i,n);
   keys[i]=(rsx_shader_key){sources[i],strlen(sources[i]),"authored","main","ps_5_0",0,0};
   if(i==0 || i>2 || place(&keys[i])==place(&keys[0]))break;
  }
 }
 for(unsigned i=0;i<KEYS;i++)CHECK(store(i,i));
 wchar_t path[1200];file_of(&keys[3],path);
 /* Files that are none of the cache, or not of this compiler: */
 static const unsigned char junk[32]={1,2,3,4,5,6,7,8};static const char ones[]="1111111111111111111111111111111111111111111111111111111111111111";
 wchar_t name[80];
 copy_file(path,L"notes.bin",0,NULL,0);                         /* no hash for a name */
 _snwprintf(name,80,L"%hsA.bin",ones+1);copy_file(path,name,0,NULL,0);      /* a capital letter */
 _snwprintf(name,80,L"%hs.bin",ones);copy_file(path,name,0,NULL,0);         /* another name than its header says */
 wchar_t leaf[1200];_snwprintf(leaf,1200,L"%ls\\%hs2.bin",directory,ones+1);CHECK(CreateDirectoryW(leaf,NULL));
 _snwprintf(leaf,1200,L"%ls\\%hs3.bin",directory,ones+1);{FILE* f=_wfopen(leaf,L"wb");CHECK(f!=NULL);CHECK(!fclose(f));}    /* empty */
 file_of(&keys[KEYS],path);CHECK(store(KEYS,KEYS));{FILE* f=_wfopen(path,L"r+b");CHECK(f!=NULL);CHECK(!fseek(f,88,SEEK_SET));CHECK(fwrite(junk,1,32,f)==32);CHECK(!fclose(f));}   /* another compiler */
 /* Loads during the preload: from the disk or from memory, never without an answer. */
 HANDLE thread=CreateThread(NULL,0,reader,NULL,0,NULL);CHECK(thread!=NULL);while(done_loads<20)Sleep(1);
 CHECK(rsx_shader_disk_preload(&cache)==KEYS);CHECK(cache.image_count==KEYS);
 {const LONG at=done_loads;while(done_loads<at+200)Sleep(1);}
 InterlockedExchange(&stop_loads,1);CHECK(WaitForSingleObject(thread,10000)==WAIT_OBJECT_0);CloseHandle(thread);CHECK(!failed_loads);
 CHECK(!rsx_shader_disk_preload(&cache));                       /* once for a run */
 CHECK(!loads(KEYS,KEYS));
 size_t total=0;
 for(unsigned i=0;i<KEYS;i++){WIN32_FILE_ATTRIBUTE_DATA a;file_of(&keys[i],path);CHECK(GetFileAttributesExW(path,GetFileExInfoStandard,&a));total+=a.nFileSizeLow;CHECK(DeleteFileW(path));}
 CHECK(cache.image_bytes==total);
 for(unsigned i=0;i<KEYS;i++)CHECK(loads(i,i));                 /* the files are gone: the bytes come from memory */
 rsx_shader_key other=keys[0];void* data=NULL;size_t bytes=0;
 other.flags1=1;CHECK(!rsx_shader_disk_load(&cache,&other,&data,&bytes));
 other=keys[0];other.entry="other";CHECK(!rsx_shader_disk_load(&cache,&other,&data,&bytes));
 /* A refused program leaves memory too. Take the key that has the common place
  * of 0, 1 and 2: the keys behind it in the table stay. */
 unsigned o[KEYS]={KEYS},n=1;const rsx_shader_disk_image* common=&cache.images[place(&keys[0])];
 for(unsigned i=0;i<KEYS;i++)if(!memcmp(common->hash,hash_of(&keys[i]),32))o[0]=i;
 CHECK(o[0]<KEYS);
 for(unsigned i=0;i<KEYS;i++)if(i!=o[0])o[n++]=i;
 rsx_shader_disk_remove(&cache,&keys[o[0]]);CHECK(!loads(o[0],o[0]));for(unsigned i=1;i<KEYS;i++)CHECK(loads(o[i],o[i]));
 CHECK(store(o[0],o[3]));CHECK(loads(o[0],o[3]));               /* the new file, not the old image */
 CHECK(store(o[1],o[4]));CHECK(loads(o[1],o[4]));
 /* A damaged image does not answer: the file does, when it is there. */
 for(unsigned i=0;i<2u*RSX_SHADER_DISK_IMAGES;i++)if(cache.images[i].size)cache.images[i].bytes[cache.images[i].size-1]^=1;
 CHECK(!loads(o[2],o[2]));CHECK(store(o[2],o[2]));CHECK(loads(o[2],o[2]));CHECK(!loads(o[3],o[3]));
 /* A file that is removed or replaced between its read and its entry. */
 start();CHECK(store(0,0));after_read=remove_first;CHECK(rsx_shader_disk_preload(&cache)==0);CHECK(!after_read);CHECK(!loads(0,0));
 start();CHECK(store(0,0));after_read=store_first;CHECK(rsx_shader_disk_preload(&cache)==0);CHECK(!after_read);CHECK(loads(0,1));
 /* A refused program whose file cannot be deleted, because another program has it open: neither
  * the image nor a later preload gives it, by its key or by its bytes. A new store ends that. */
 for(int late=0;late<2;late++){
  start();CHECK(store(0,0));CHECK(store(3,3));if(!late)CHECK(rsx_shader_disk_preload(&cache)==2);
  CHECK(payload(0)==!late);file_of(&keys[0],path);
  HANDLE held=CreateFileW(path,GENERIC_READ,FILE_SHARE_READ,NULL,OPEN_EXISTING,FILE_ATTRIBUTE_NORMAL,NULL);CHECK(held!=INVALID_HANDLE_VALUE);
  rsx_shader_disk_invalidate(&cache,&keys[0],1);CHECK(cache.blocked_count==1);
  if(late)CHECK(rsx_shader_disk_preload(&cache)==1);
  CHECK(!loads(0,0));CHECK(!payload(0));CHECK(loads(3,3));CHECK(payload(3));
  CHECK(CloseHandle(held));CHECK(store(0,0));CHECK(!cache.blocked_count);CHECK(loads(0,0));
 }
 /* A refused program without a key: the cache gives nothing more, memory neither. */
 start();CHECK(store(0,0));CHECK(rsx_shader_disk_preload(&cache)==1);CHECK(payload(0));
 {rsx_shader_key none=keys[0];none.name=NULL;rsx_shader_disk_invalidate(&cache,&none,1);}
 CHECK(cache.stop_reads);CHECK(!loads(0,0));CHECK(!payload(0));
 /* A name that lies: the header has the hash of key 1, the key inside is key 0. */
 start();CHECK(store(0,0));file_of(&keys[0],path);
 {wchar_t target[1200];file_of(&keys[1],target);copy_file(path,wcsrchr(target,L'\\')+1,24,hash_of(&keys[1]),32);}
 CHECK(rsx_shader_disk_preload(&cache)==2);CHECK(loads(0,0));CHECK(!loads(1,1));
 /* More files than the table takes: the others stay on the disk. */
 start();for(unsigned i=0;i<KEYS+6;i++)CHECK(store(i,i));
 CHECK(rsx_shader_disk_preload(&cache)==RSX_SHADER_DISK_IMAGES);for(unsigned i=0;i<KEYS+6;i++)CHECK(loads(i,i));
 printf("PASS shader files in memory: checks=%u\n",checks);return 0;
}
