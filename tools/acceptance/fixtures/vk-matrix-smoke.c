/* Tiny subgroup MMA and narrow-arithmetic smoke test. All descriptors are SSBOs; no BDA. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <vulkan/vulkan.h>

#define CHECK(x) do { if (!(x)) { fprintf(stderr,"CHECK %s at %d\n",#x,__LINE__); exit(2); } } while (0)
#define VK(x) do { VkResult r_=(x); if (r_ != VK_SUCCESS) { fprintf(stderr,"%s: VkResult %d\n",#x,r_); exit(2); } } while (0)
#define NEL(x) (sizeof(x)/sizeof*(x))

typedef struct { const char *label; const char *shader; VkComponentTypeKHR low, acc; } Mode;
static const Mode modes[] = {
    {"f16-f32", "f16-f32.spv", VK_COMPONENT_TYPE_FLOAT16_KHR, VK_COMPONENT_TYPE_FLOAT32_KHR},
    {"f16-f16", "f16-f16.spv", VK_COMPONENT_TYPE_FLOAT16_KHR, VK_COMPONENT_TYPE_FLOAT16_KHR},
    {"i8-i32", "i8-i32.spv", VK_COMPONENT_TYPE_SINT8_KHR, VK_COMPONENT_TYPE_SINT32_KHR},
    {"u8-u32", "u8-u32.spv", VK_COMPONENT_TYPE_UINT8_KHR, VK_COMPONENT_TYPE_UINT32_KHR},
};

typedef struct { VkBuffer buf; VkDeviceMemory mem; void *map; VkDeviceSize size; } Buf;

static void unsupported(const char *why) { printf("UNSUPPORTED %s\n",why); exit(77); }

static size_t size_of(VkComponentTypeKHR t) {
    switch (t) {
    case VK_COMPONENT_TYPE_FLOAT16_KHR: return 2;
    case VK_COMPONENT_TYPE_SINT8_KHR: case VK_COMPONENT_TYPE_UINT8_KHR: return 1;
    case VK_COMPONENT_TYPE_FLOAT32_KHR: case VK_COMPONENT_TYPE_SINT32_KHR: case VK_COMPONENT_TYPE_UINT32_KHR: return 4;
    default: CHECK(0); return 0;
    }
}

static void write_value(void *base, VkComponentTypeKHR t, unsigned i, int v) {
    switch (t) {
    case VK_COMPONENT_TYPE_FLOAT16_KHR: ((_Float16 *)base)[i]=(_Float16)v; break;
    case VK_COMPONENT_TYPE_FLOAT32_KHR: ((float *)base)[i]=(float)v; break;
    case VK_COMPONENT_TYPE_SINT8_KHR: ((int8_t *)base)[i]=(int8_t)v; break;
    case VK_COMPONENT_TYPE_UINT8_KHR: ((uint8_t *)base)[i]=(uint8_t)v; break;
    case VK_COMPONENT_TYPE_SINT32_KHR: ((int32_t *)base)[i]=v; break;
    case VK_COMPONENT_TYPE_UINT32_KHR: ((uint32_t *)base)[i]=(uint32_t)v; break;
    default: CHECK(0);
    }
}

static double read_acc(const void *base, VkComponentTypeKHR t, unsigned i) {
    switch (t) {
    case VK_COMPONENT_TYPE_FLOAT16_KHR: return ((const _Float16 *)base)[i];
    case VK_COMPONENT_TYPE_FLOAT32_KHR: return ((const float *)base)[i];
    case VK_COMPONENT_TYPE_SINT32_KHR: return ((const int32_t *)base)[i];
    case VK_COMPONENT_TYPE_UINT32_KHR: return ((const uint32_t *)base)[i];
    default: CHECK(0); return 0;
    }
}

/* Small bounded integers make every reference sum exactly representable even in half. */
static int av(unsigned row, unsigned k, int shift) { return (int)((3*row + 5*k + 2*row*k + 5) % 7) - shift; }
static int bv(unsigned k, unsigned col, int shift) { return (int)((11*k + 3*col + k*col + 1) % 7) - shift; }
static int cv(unsigned row, unsigned col, int shift) { return 1 + (int)((3*row + 2*col) % 5) - shift; }

static Buf create_buffer(VkDevice d, const VkPhysicalDeviceMemoryProperties *mp, VkDeviceSize size) {
    Buf b = {.size=size};
    VkBufferCreateInfo bc={.sType=VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO,.size=size,.usage=VK_BUFFER_USAGE_STORAGE_BUFFER_BIT,.sharingMode=VK_SHARING_MODE_EXCLUSIVE};
    VK(vkCreateBuffer(d,&bc,NULL,&b.buf));
    VkMemoryRequirements req;
    vkGetBufferMemoryRequirements(d,b.buf,&req);
    uint32_t type=0;
    const VkMemoryPropertyFlags flags=VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT|VK_MEMORY_PROPERTY_HOST_COHERENT_BIT;
    while (type < mp->memoryTypeCount && (!(req.memoryTypeBits&(1u<<type)) || (mp->memoryTypes[type].propertyFlags&flags)!=flags)) ++type;
    if (type==mp->memoryTypeCount) unsupported("host-visible coherent SSBO memory");
    VkMemoryAllocateInfo ai={.sType=VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO,.allocationSize=req.size,.memoryTypeIndex=type};
    VK(vkAllocateMemory(d,&ai,NULL,&b.mem)); VK(vkBindBufferMemory(d,b.buf,b.mem,0));
    VK(vkMapMemory(d,b.mem,0,size,0,&b.map));
    return b;
}

static VkShaderModule load_shader(VkDevice d,const char *root,const char *name) {
    char path[4096]; int len=snprintf(path,sizeof(path),"%s/%s",root,name); CHECK(len>0 && (size_t)len<sizeof(path));
    FILE *f=fopen(path,"rb"); if (!f) perror(path); CHECK(f);
    CHECK(fseek(f,0,SEEK_END)==0); long n=ftell(f); CHECK(n>=20 && n<=65536 && (n%4)==0); CHECK(fseek(f,0,SEEK_SET)==0);
    uint32_t *code=malloc((size_t)n); CHECK(code && fread(code,1,(size_t)n,f)==(size_t)n); CHECK(fclose(f)==0 && code[0]==0x07230203);
    VkShaderModuleCreateInfo ci={.sType=VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO,.codeSize=(size_t)n,.pCode=code};
    VkShaderModule module; VK(vkCreateShaderModule(d,&ci,NULL,&module)); free(code); return module;
}

static bool one_shape(VkDevice d, VkQueue q, VkCommandPool pool, VkPipelineLayout pl, VkDescriptorSetLayout sl,
                      const VkPhysicalDeviceMemoryProperties *mp, const Mode *mode, VkShaderModule shader,
                      const VkCooperativeMatrixPropertiesKHR *s, uint32_t subgroup, bool skip) {
    const uint32_t M=s->MSize,N=s->NSize,K=s->KSize;
    CHECK(M>0 && M<=64 && N>0 && N<=64 && K>0 && K<=64);
    const size_t lo=size_of(mode->low), acc=size_of(mode->acc);
    Buf b[] = {create_buffer(d,mp,M*K*lo),create_buffer(d,mp,K*N*lo),create_buffer(d,mp,M*N*acc),create_buffer(d,mp,(M*N+1)*acc)};
    const int shift=mode->low==VK_COMPONENT_TYPE_UINT8_KHR ? 0 : 3;
    for (unsigned i=0; i<M; ++i) for (unsigned k=0; k<K; ++k) write_value(b[0].map,mode->low,i*K+k,av(i,k,shift));
    for (unsigned k=0; k<K; ++k) for (unsigned j=0; j<N; ++j) write_value(b[1].map,mode->low,k*N+j,bv(k,j,shift));
    for (unsigned i=0; i<M; ++i) for (unsigned j=0; j<N; ++j) write_value(b[2].map,mode->acc,i*N+j,cv(i,j,shift));
    memset(b[3].map,0xcc,(size_t)b[3].size);

    const uint32_t spec[]={M,N,K,subgroup};
    VkSpecializationMapEntry entries[4];
    for (uint32_t i=0; i<4; ++i) entries[i]=(VkSpecializationMapEntry){i,i*sizeof(uint32_t),sizeof(uint32_t)};
    const VkSpecializationInfo sp={.mapEntryCount=4,.pMapEntries=entries,.dataSize=sizeof(spec),.pData=spec};
    const VkComputePipelineCreateInfo pi={.sType=VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO,
        .stage={.sType=VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO,.stage=VK_SHADER_STAGE_COMPUTE_BIT,.module=shader,.pName="main",.pSpecializationInfo=&sp},.layout=pl};
    VkPipeline pipeline; VK(vkCreateComputePipelines(d,VK_NULL_HANDLE,1,&pi,NULL,&pipeline));
    VkDescriptorPoolSize size={VK_DESCRIPTOR_TYPE_STORAGE_BUFFER,4};
    const VkDescriptorPoolCreateInfo pc={.sType=VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO,.maxSets=1,.poolSizeCount=1,.pPoolSizes=&size};
    VkDescriptorPool dp; VK(vkCreateDescriptorPool(d,&pc,NULL,&dp));
    const VkDescriptorSetAllocateInfo da={.sType=VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO,.descriptorPool=dp,.descriptorSetCount=1,.pSetLayouts=&sl};
    VkDescriptorSet set; VK(vkAllocateDescriptorSets(d,&da,&set));
    VkDescriptorBufferInfo buf[4]; VkWriteDescriptorSet ds[4];
    for (uint32_t i=0; i<4; ++i) {
        buf[i]=(VkDescriptorBufferInfo){b[i].buf,0,b[i].size};
        ds[i]=(VkWriteDescriptorSet){.sType=VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET,.dstSet=set,.dstBinding=i,.descriptorCount=1,.descriptorType=VK_DESCRIPTOR_TYPE_STORAGE_BUFFER,.pBufferInfo=buf+i};
    }
    vkUpdateDescriptorSets(d,4,ds,0,NULL);
    const VkCommandBufferAllocateInfo ca={.sType=VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO,.commandPool=pool,.level=VK_COMMAND_BUFFER_LEVEL_PRIMARY,.commandBufferCount=1};
    VkCommandBuffer cmd; VK(vkAllocateCommandBuffers(d,&ca,&cmd));
    const VkCommandBufferBeginInfo cb={.sType=VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO,.flags=VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT};
    VK(vkBeginCommandBuffer(cmd,&cb));
    const VkMemoryBarrier before={.sType=VK_STRUCTURE_TYPE_MEMORY_BARRIER,.srcAccessMask=VK_ACCESS_HOST_WRITE_BIT,.dstAccessMask=VK_ACCESS_SHADER_READ_BIT|VK_ACCESS_SHADER_WRITE_BIT};
    vkCmdPipelineBarrier(cmd,VK_PIPELINE_STAGE_HOST_BIT,VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,0,1,&before,0,NULL,0,NULL);
    vkCmdBindPipeline(cmd,VK_PIPELINE_BIND_POINT_COMPUTE,pipeline);
    vkCmdBindDescriptorSets(cmd,VK_PIPELINE_BIND_POINT_COMPUTE,pl,0,1,&set,0,NULL);
    if (!skip) vkCmdDispatch(cmd,1,1,1);
    const VkMemoryBarrier after={.sType=VK_STRUCTURE_TYPE_MEMORY_BARRIER,.srcAccessMask=VK_ACCESS_SHADER_WRITE_BIT,.dstAccessMask=VK_ACCESS_HOST_READ_BIT};
    vkCmdPipelineBarrier(cmd,VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,VK_PIPELINE_STAGE_HOST_BIT,0,1,&after,0,NULL,0,NULL);
    VK(vkEndCommandBuffer(cmd));
    const VkFenceCreateInfo fi={.sType=VK_STRUCTURE_TYPE_FENCE_CREATE_INFO}; VkFence fence;
    VK(vkCreateFence(d,&fi,NULL,&fence));
    VkSubmitInfo si={.sType=VK_STRUCTURE_TYPE_SUBMIT_INFO,.commandBufferCount=1,.pCommandBuffers=&cmd};
    VK(vkQueueSubmit(q,1,&si,fence)); VK(vkWaitForFences(d,1,&fence,VK_TRUE,3000000000));

    unsigned bad=0;
    for (unsigned i=0; i<M; ++i) for (unsigned j=0; j<N; ++j) {
        int expect=cv(i,j,shift);
        for (unsigned k=0; k<K; ++k) expect+=av(i,k,shift)*bv(k,j,shift);
        const double got=read_acc(b[3].map,mode->acc,i*N+j);
        if (got!=expect) {
            if (bad==0 && !skip) fprintf(stderr,"%s first mismatch [%u,%u] got=%g expected=%d\n",mode->label,i,j,got,expect);
            ++bad;
        }
    }
    const int scalar=av(0,0,shift)*bv(0,0,shift)+av(0,1,shift);
    const bool scalar_ok=read_acc(b[3].map,mode->acc,M*N)==scalar;
    printf("%s %ux%ux%u matrix_mismatches=%u/%u scalar=%s\n",mode->label,M,N,K,bad,M*N,scalar_ok?"match":"mismatch");
    vkDestroyFence(d,fence,NULL); vkFreeCommandBuffers(d,pool,1,&cmd);
    vkDestroyDescriptorPool(d,dp,NULL); vkDestroyPipeline(d,pipeline,NULL);
    for (size_t i=0; i<NEL(b); ++i) {vkUnmapMemory(d,b[i].mem); vkDestroyBuffer(d,b[i].buf,NULL); vkFreeMemory(d,b[i].mem,NULL);}
    return bad==0 && scalar_ok;
}

int main(int argc,char **argv) {
    setvbuf(stdout,NULL,_IOLBF,0);
    CHECK(argc==2 || (argc==3 && strcmp(argv[2],"--negative-skip-dispatch")==0));
    const bool skip=argc==3;
    Dl_info lib;
    CHECK(dladdr((const void*)vkGetInstanceProcAddr,&lib) && lib.dli_fname && !strcmp(lib.dli_fname,"/system/lib64/libvulkan.so"));
    PFN_vkEnumerateInstanceVersion version=(PFN_vkEnumerateInstanceVersion)vkGetInstanceProcAddr(NULL,"vkEnumerateInstanceVersion");
    if (!version) unsupported("loader older than Vulkan 1.1");
    uint32_t api=0; VK(version(&api)); if (api<VK_API_VERSION_1_3) unsupported("Vulkan 1.3 loader");
    const VkApplicationInfo ai={.sType=VK_STRUCTURE_TYPE_APPLICATION_INFO,.pApplicationName="llvm-vulkan-matrix-check",.apiVersion=VK_API_VERSION_1_3};
    const VkInstanceCreateInfo ii={.sType=VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO,.pApplicationInfo=&ai};
    VkInstance instance; VK(vkCreateInstance(&ii,NULL,&instance));
    uint32_t count=0; VK(vkEnumeratePhysicalDevices(instance,&count,NULL)); if (count!=1) unsupported("requires a single visible Vulkan device");
    VkPhysicalDevice p; VK(vkEnumeratePhysicalDevices(instance,&count,&p)); CHECK(count==1);
    VkPhysicalDeviceSubgroupProperties subgroup={.sType=VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_SUBGROUP_PROPERTIES};
    VkPhysicalDeviceProperties2 props={.sType=VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_PROPERTIES_2,.pNext=&subgroup};
    vkGetPhysicalDeviceProperties2(p,&props);
    printf("DEVICE %s vendor=0x%x device=0x%x driver=0x%x api=%u.%u.%u loader=%s subgroup=%u\n",props.properties.deviceName,props.properties.vendorID,
        props.properties.deviceID,props.properties.driverVersion,VK_API_VERSION_MAJOR(props.properties.apiVersion),VK_API_VERSION_MINOR(props.properties.apiVersion),
        VK_API_VERSION_PATCH(props.properties.apiVersion),lib.dli_fname,subgroup.subgroupSize);
    if (props.properties.apiVersion<VK_API_VERSION_1_3 || props.properties.deviceType==VK_PHYSICAL_DEVICE_TYPE_CPU) unsupported("native Vulkan 1.3 GPU");
    if (subgroup.subgroupSize==0 || !(subgroup.supportedStages&VK_SHADER_STAGE_COMPUTE_BIT)) unsupported("compute subgroup");
    uint32_t ec=0; VK(vkEnumerateDeviceExtensionProperties(p,NULL,&ec,NULL)); CHECK(ec<4096);
    VkExtensionProperties *ext=calloc(ec?ec:1,sizeof(*ext)); CHECK(ext); VK(vkEnumerateDeviceExtensionProperties(p,NULL,&ec,ext));
    bool has=false; for (uint32_t i=0; i<ec; ++i) has|=!strcmp(ext[i].extensionName,VK_KHR_COOPERATIVE_MATRIX_EXTENSION_NAME);
    free(ext); if (!has) unsupported(VK_KHR_COOPERATIVE_MATRIX_EXTENSION_NAME);
    VkPhysicalDeviceCooperativeMatrixFeaturesKHR cm={.sType=VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_COOPERATIVE_MATRIX_FEATURES_KHR};
    VkPhysicalDeviceVulkan13Features f13={.sType=VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_3_FEATURES,.pNext=&cm};
    VkPhysicalDeviceVulkan12Features f12={.sType=VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_2_FEATURES,.pNext=&f13};
    VkPhysicalDeviceVulkan11Features f11={.sType=VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_1_FEATURES,.pNext=&f12};
    VkPhysicalDeviceFeatures2 f={.sType=VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_FEATURES_2,.pNext=&f11}; vkGetPhysicalDeviceFeatures2(p,&f);
    if (!cm.cooperativeMatrix || !f13.maintenance4 || !f12.vulkanMemoryModel) unsupported("cooperative matrix, maintenance4, Vulkan memory model");
    bool fp16=f11.storageBuffer16BitAccess && f12.shaderFloat16, int8=f12.storageBuffer8BitAccess && f12.shaderInt8;
    if (!fp16 && !int8) unsupported("FP16 and INT8 arithmetic and storage");
    cm=(VkPhysicalDeviceCooperativeMatrixFeaturesKHR){.sType=VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_COOPERATIVE_MATRIX_FEATURES_KHR,.cooperativeMatrix=VK_TRUE};
    f13=(VkPhysicalDeviceVulkan13Features){.sType=VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_3_FEATURES,.pNext=&cm,.maintenance4=VK_TRUE};
    f12=(VkPhysicalDeviceVulkan12Features){.sType=VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_2_FEATURES,.pNext=&f13,.vulkanMemoryModel=VK_TRUE,.storageBuffer8BitAccess=int8,.shaderInt8=int8,.shaderFloat16=fp16};
    f11=(VkPhysicalDeviceVulkan11Features){.sType=VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_1_FEATURES,.pNext=&f12,.storageBuffer16BitAccess=fp16};
    uint32_t nq=0; vkGetPhysicalDeviceQueueFamilyProperties(p,&nq,NULL); CHECK(nq>0 && nq<128);
    VkQueueFamilyProperties *qs=calloc(nq,sizeof(*qs)); CHECK(qs); vkGetPhysicalDeviceQueueFamilyProperties(p,&nq,qs);
    uint32_t qid=0; while (qid<nq && (!(qs[qid].queueFlags&VK_QUEUE_COMPUTE_BIT) || !qs[qid].queueCount)) ++qid;
    free(qs); if(qid==nq) unsupported("compute queue family");
    const float pri=1.0f; const char *ext_name=VK_KHR_COOPERATIVE_MATRIX_EXTENSION_NAME;
    VkDeviceQueueCreateInfo qi={.sType=VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO,.queueFamilyIndex=qid,.queueCount=1,.pQueuePriorities=&pri};
    VkDeviceCreateInfo di={.sType=VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO,.pNext=&f11,.queueCreateInfoCount=1,.pQueueCreateInfos=&qi,.enabledExtensionCount=1,.ppEnabledExtensionNames=&ext_name};
    VkDevice d; VkQueue q; VK(vkCreateDevice(p,&di,NULL,&d)); vkGetDeviceQueue(d,qid,0,&q);
    printf("ENABLED fp16=%d int8=%d coopmat=1 bda=%d\n",fp16,int8,f12.bufferDeviceAddress);
    VkPhysicalDeviceMemoryProperties mp; vkGetPhysicalDeviceMemoryProperties(p,&mp);
    VkDescriptorSetLayoutBinding binds[4];
    for (uint32_t i=0; i<4; ++i) binds[i]=(VkDescriptorSetLayoutBinding){.binding=i,.descriptorType=VK_DESCRIPTOR_TYPE_STORAGE_BUFFER,.descriptorCount=1,.stageFlags=VK_SHADER_STAGE_COMPUTE_BIT};
    VkDescriptorSetLayoutCreateInfo sci={.sType=VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO,.bindingCount=4,.pBindings=binds};
    VkDescriptorSetLayout sl; VK(vkCreateDescriptorSetLayout(d,&sci,NULL,&sl));
    VkPipelineLayoutCreateInfo li={.sType=VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO,.setLayoutCount=1,.pSetLayouts=&sl};
    VkPipelineLayout pl; VK(vkCreatePipelineLayout(d,&li,NULL,&pl));
    VkCommandPoolCreateInfo ci={.sType=VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO,.queueFamilyIndex=qid};
    VkCommandPool pool; VK(vkCreateCommandPool(d,&ci,NULL,&pool));
    PFN_vkGetPhysicalDeviceCooperativeMatrixPropertiesKHR get=(PFN_vkGetPhysicalDeviceCooperativeMatrixPropertiesKHR)vkGetInstanceProcAddr(instance,"vkGetPhysicalDeviceCooperativeMatrixPropertiesKHR"); CHECK(get);
    uint32_t n=0; VK(get(p,&n,NULL)); CHECK(n<1024); VkCooperativeMatrixPropertiesKHR *s=calloc(n?n:1,sizeof(*s)); CHECK(s);
    for (uint32_t i=0;i<n;++i) s[i].sType=VK_STRUCTURE_TYPE_COOPERATIVE_MATRIX_PROPERTIES_KHR;
    uint32_t exact=n; VK(get(p,&exact,s)); CHECK(exact==n);
    unsigned failed=0,done=0,missing=0;
    for (size_t i=0;i<NEL(modes);++i) {
        bool permitted=(i<2)?fp16:int8; unsigned hits=0; VkShaderModule shader=VK_NULL_HANDLE;
        for (uint32_t j=0;permitted && j<n;++j) {
            const Mode *v=modes+i;
            const VkCooperativeMatrixPropertiesKHR *t=s+j;
            if (t->AType!=v->low || t->BType!=v->low || t->CType!=v->acc || t->ResultType!=v->acc || t->scope!=VK_SCOPE_SUBGROUP_KHR || t->saturatingAccumulation) continue;
            if (!t->MSize || t->MSize>64 || !t->NSize || t->NSize>64 || !t->KSize || t->KSize>64) {printf("SKIP_SHAPE %s %ux%ux%u outside smoke size limit\n",v->label,t->MSize,t->NSize,t->KSize);continue;}
            if (!shader) shader=load_shader(d,argv[1],v->shader);
            ++hits; ++done; failed+=!one_shape(d,q,pool,pl,sl,&mp,v,shader,t,subgroup.subgroupSize,skip);
        }
        if (shader) vkDestroyShaderModule(d,shader,NULL);
        if (hits==0) {printf("UNSUPPORTED_MODE %s\n",modes[i].label);++missing;}
    }
    free(s); vkDestroyCommandPool(d,pool,NULL); vkDestroyPipelineLayout(d,pl,NULL); vkDestroyDescriptorSetLayout(d,sl,NULL);
    vkDestroyDevice(d,NULL); vkDestroyInstance(instance,NULL);
    printf("RESULT executed=%u failed=%u unsupported_modes=%u skip_dispatch=%u\n",done,failed,missing,skip);
    if (failed || (skip && done)) return 1;
    if (missing || !done) return 77;
    return 0;
}
