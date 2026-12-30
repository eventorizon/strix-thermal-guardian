# SPDX-License-Identifier: GPL-2.0-or-later
"""Check v7.0 AMDGPU field layout and driver copies against upstream C."""
from pathlib import Path
import tempfile, hashlib, subprocess, os, sys
FILES={
    'kgd_pp_interface.h':'56c8d68c25616b01a1e541513a9b911efe713da1b9fdd51453691114318848b6',
    'smu14_driver_if_v14_0_0.h':'a95766a3778c539d0e7b6930282af19d80a67b24014b8c3ff3e1995ccf8ba23c',
    'smu_v14_0_0_ppt.c':'7beac41452b00757826c8c57c49dcb8d46fee84ed7a6805d7f24dc7d72f5ca00',
}
def checked(root,name):
    b=(root/name).read_bytes()
    if hashlib.sha256(b).hexdigest()!=FILES[name]:
        raise ValueError('Expected upstream Linux v7.0 file '+name)
    return b.decode()

def block(s,first,last):
    a=s.index(first)
    return s[a:s.index(last,a)+len(last)]+'\n'

def check(root):
    header,fw,drv=[checked(root,k) for k in FILES]
    structs=block(header,'struct metrics_table_header {','};')+block(header,'struct gpu_metrics_v3_0 {','};')
    smu='typedef struct {\n'+block(fw,'uint16_t CoreFrequency[16];','} SmuMetrics_t;')
    copy=block(drv,'gpu_metrics->temperature_gfx = metrics.GfxTemperature;', 'gpu_metrics->time_filter_alphavalue = metrics.FilterAlphaValue;')
    code='''
#include <stdint.h>
#include <stddef.h>
#include <string.h>
#include <assert.h>
#include <stdio.h>
'''+structs+smu+'''
#define CHECK(F,O) _Static_assert(offsetof(struct gpu_metrics_v3_0, F) == O, #F)
_Static_assert(sizeof(struct gpu_metrics_v3_0)==264, "ABI");
CHECK(temperature_gfx,4); CHECK(temperature_soc,6); CHECK(temperature_core,8);
CHECK(average_core_c0_activity,62); CHECK(system_clock_counter,104);
CHECK(average_apu_power,120); CHECK(average_gfx_power,124); CHECK(average_all_core_power,132);
CHECK(average_core_power,136); CHECK(current_coreclk,190);
CHECK(throttle_residency_prochot,228);
CHECK(throttle_residency_spl,232);
CHECK(throttle_residency_fppt,236);
CHECK(throttle_residency_sppt,240);
CHECK(throttle_residency_thm_core,244);
CHECK(throttle_residency_thm_gfx,248);
CHECK(throttle_residency_thm_soc,252);
CHECK(time_filter_alphavalue,256);
int main(void)
{
    struct gpu_metrics_v3_0 d, *gpu_metrics=&d;
    for (unsigned int pass=0; pass<3; pass++) {
        SmuMetrics_t metrics={0};
        memset(&d,0xff,sizeof d);
        for (int i=0;i<16;++i) {
            metrics.CorePower[i]=40+i;
            metrics.CoreFrequency[i]=1900+i;
            metrics.CoreTemperature[i]=pass==0?0:pass==1?3000+i:65535;
            metrics.CoreC0Residency[i]=10+i;
        }
        metrics.ThrottleResidency_PROCHOT=100+pass;
        metrics.ThrottleResidency_SPL=102+pass;
        metrics.ThrottleResidency_FPPT=104+pass;
        metrics.ThrottleResidency_SPPT=106+pass;
        metrics.ThrottleResidency_THM_CORE=108+pass;
        metrics.ThrottleResidency_THM_GFX=110+pass;
        metrics.ThrottleResidency_THM_SOC=112+pass;
'''+copy+'''
        assert(d.throttle_residency_prochot==100+pass);
        assert(d.throttle_residency_spl==102+pass);
        assert(d.throttle_residency_fppt==104+pass);
        assert(d.throttle_residency_sppt==106+pass);
        assert(d.throttle_residency_thm_core==108+pass);
        assert(d.throttle_residency_thm_gfx==110+pass);
        assert(d.throttle_residency_thm_soc==112+pass);
        for (int i=0;i<16;++i) {
            assert(d.temperature_core[i]==metrics.CoreTemperature[i]);
            assert(d.average_core_power[i]==40+i);
            assert(d.current_coreclk[i]==1900+i);
            assert(d.average_core_c0_activity[i]==10+i);
        }
    }
    puts("PASS: v3.0 offsets, 3 firmware fixtures, four arrays of 16 cells, seven residency counters");
    return 0;
}
'''
    with tempfile.TemporaryDirectory() as work:
        subprocess.run([os.environ.get('CC','cc'),'-std=c11','-Wall','-Werror','-x','c','-','-o','abi'], input=code, text=True, cwd=work,check=True)
        subprocess.run(['./abi'],cwd=work,check=True)
if __name__=='__main__':check(Path(sys.argv[1]))
