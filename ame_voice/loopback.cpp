#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <mmdeviceapi.h>
#include <audioclient.h>
#include <audioclientactivationparams.h>
#include <wrl.h>
#include <wrl/implements.h>
#include <stdio.h>
#include <stdlib.h>
#include <fcntl.h>
#include <io.h>

using namespace Microsoft::WRL;

class Completion final : public RuntimeClass<RuntimeClassFlags<ClassicCom>,
                                IActivateAudioInterfaceCompletionHandler, FtmBase> {
public:
    HANDLE done = CreateEventW(nullptr, FALSE, FALSE, nullptr);
    HRESULT result = E_PENDING;
    ComPtr<IAudioClient> client;
    ~Completion(){CloseHandle(done);}
    STDMETHOD(ActivateCompleted)(IActivateAudioInterfaceAsyncOperation *op) override {
        ComPtr<IUnknown> ptr;
        HRESULT hr=op->GetActivateResult(&result,&ptr);
        if (FAILED(hr)) result=hr;
        else if (SUCCEEDED(result)) result=ptr.As(&client);
        SetEvent(done);
        return S_OK;
    }
};
#define CHECK(call) do { HRESULT res=(call); if (FAILED(res)) {fprintf(stderr,"line %d HRESULT 0x%08lX\n",__LINE__,res);return 3;} } while(0)
int main(int argc, char **argv) {
    if (argc!=2) return 1;
    DWORD pid = strtoul(argv[1],nullptr,10);
    if(!pid) return 1;
    HANDLE proc=OpenProcess(SYNCHRONIZE,FALSE,pid);
    if(!proc) return 2;
    CHECK(CoInitializeEx(nullptr,COINIT_MULTITHREADED));
    AUDIOCLIENT_ACTIVATION_PARAMS params{};
    params.ActivationType=AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK;
    params.ProcessLoopbackParams.TargetProcessId=pid;
    params.ProcessLoopbackParams.ProcessLoopbackMode=PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE;
    PROPVARIANT prop{};
    prop.vt=VT_BLOB;
    prop.blob.cbSize=sizeof(params);
    prop.blob.pBlobData=reinterpret_cast<BYTE *>(&params);
    auto callback=Make<Completion>();
    ComPtr<IActivateAudioInterfaceAsyncOperation> op;
    CHECK(ActivateAudioInterfaceAsync(VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK,__uuidof(IAudioClient),&prop,callback.Get(),&op));
    if(WaitForSingleObject(callback->done,8000)!=WAIT_OBJECT_0)return 4;
    CHECK(callback->result);
    auto client=callback->client;
    WAVEFORMATEX fmt{WAVE_FORMAT_PCM,2,48000,192000,4,16,0};
    HANDLE ready=CreateEventW(nullptr,FALSE,FALSE,nullptr);
    DWORD flags=AUDCLNT_STREAMFLAGS_LOOPBACK|AUDCLNT_STREAMFLAGS_EVENTCALLBACK|AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM|AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY;
    CHECK(client->Initialize(AUDCLNT_SHAREMODE_SHARED,flags,200000,0,&fmt,nullptr));
    CHECK(client->SetEventHandle(ready));
    ComPtr<IAudioCaptureClient> cap;
    CHECK(client->GetService(IID_PPV_ARGS(&cap)));
    _setmode(_fileno(stdout),_O_BINARY);
    setvbuf(stdout,nullptr,_IONBF,0);
    CHECK(client->Start());
    const HANDLE handles[]={proc,ready};
    fprintf(stderr,"ready\n");fflush(stderr);
    while(true){
        DWORD which=WaitForMultipleObjects(2,handles,FALSE,1500);
        if(which==WAIT_TIMEOUT)continue;
        if(which!=WAIT_OBJECT_0+1)break;
        for(;;){
            UINT32 avail=0;
            CHECK(cap->GetNextPacketSize(&avail));
            if(!avail)break;
            BYTE* data=nullptr;
            UINT32 n=0;
            DWORD state=0;
            CHECK(cap->GetBuffer(&data,&n,&state,nullptr,nullptr));
            // Convert stereo to mono. Silent packets still advance the clock.
            short *p=reinterpret_cast<short *>(data);
            short tmp[8192]{};
            for(UINT32 i=0;i<n;){
                UINT32 len=n-i<8192?n-i:8192;
                if(data && !(state&AUDCLNT_BUFFERFLAGS_SILENT)){
                    for(UINT32 j=0;j<len;++j)tmp[j]=short((int(p[(i+j)*2])+int(p[(i+j)*2+1]))/2);
                }
                if(fwrite(tmp,2,len,stdout)!=len)return 0;
                i+=len;
            }
            CHECK(cap->ReleaseBuffer(n));
        }
    }
    client->Stop(); CloseHandle(ready);CloseHandle(proc);
    return 0;
}
