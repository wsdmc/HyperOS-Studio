#include "../source/lhdc_native.cpp"
#include <vector>
static uint32_t packets=0;
static uint32_t frames=0;
static uint32_t errors=0;
static uint32_t laststamp=0;
uint32_t pcm(uint8_t* b,uint32_t n) { for(uint32_t i=0;i<n;++i)b[i]=uint8_t(i*13);return n; }
bool enqueue(BtHdr* p,size_t,uint32_t) {
 uint32_t stamp=0;std::memcpy(&stamp,p+1,4);
 if(p->len==0 || p->len>gEncoder.mtu || (packets && stamp<=laststamp))++errors;
 laststamp=stamp;++packets;frames+=(p->layerSpecific>>2)&0x3f;
 std::free(p);return true;
}
int main() {
 gCodecType=19;
 for(uint8_t sr: {uint8_t(0x20),uint8_t(0x10),uint8_t(0x04),uint8_t(0x01)}) {
  for(uint8_t bits: {uint8_t(4),uint8_t(2),uint8_t(1)}) {
   for(uint8_t ll: {uint8_t(0),uint8_t(0x40)}) {
    uint8_t config[512]{};
    const uint8_t ota[14]={13,0,0xff,0x3a,5,0,0,0x35,0x4c,sr,bits,0x11,ll,0};
    std::memcpy(config+301,ota,14);
    EncoderPeerParams peer{true,true,1000};
    packets=0;frames=0;errors=0;laststamp=0;
    bridgeEncoderInit(&peer,config,pcm,enqueue);
    if(!gEncoderReady.load()) {printf("INIT_FAIL sr=%u bits=%u ll=%u\n",sr,bits,ll);return 1;}
    for(uint64_t i=1;i<=30;++i)bridgeSendFrames(i*bridgeGetInterval()*1000);
    printf("sr=%u bits=%u interval=%llu packets=%u frames=%u errors=%u\n",
      gEncoder.sampleRate,gEncoder.bitsPerSample,(unsigned long long)bridgeGetInterval(),packets,frames,errors);
    if(!packets || errors)return 2;
    bridgeEncoderCleanup();
   }
  }
 }
 return 0;
}
