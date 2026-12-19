/* Minimal board support for the Studio QEMU STM32F407 Explorer model only. No physical I/O. */
#include <rtthread.h>
#include <rthw.h>
#include <stdint.h>
#define REG(a) (*(volatile uint32_t *)(a))
#define UART_SR REG(0x40011000u)
#define UART_DR REG(0x40011004u)
#define UART_BRR REG(0x40011008u)
#define UART_CR1 REG(0x4001100cu)
extern uint32_t _sdata[],_edata[],_sidata[],_sbss[],_ebss[],_estack[];
extern void PendSV_Handler(void);
extern void HardFault_Handler(void);
void Reset_Handler(void);
void SysTick_Handler(void);
__attribute__((used,section(".isr_vector")))
const uintptr_t vectors[16]={
 [0]=(uintptr_t)_estack,[1]=(uintptr_t)Reset_Handler,[3]=(uintptr_t)HardFault_Handler,
 [14]=(uintptr_t)PendSV_Handler,[15]=(uintptr_t)SysTick_Handler
};
void Reset_Handler(void)
{
    REG(0xe000ed88u) |= 0xfu<<20;
    REG(0xe000ed08u) = 0x08000000u;
    __asm volatile("dsb\nisb" ::: "memory");
    uint32_t *s=_sidata;
    for (uint32_t *d=_sdata;d<_edata;d++) *d=*s++;
    for (uint32_t *d=_sbss;d<_ebss;d++) *d=0;
    entry();
    for (;;) {}
}
static struct rt_device uart;
static rt_ssize_t uart_write(rt_device_t dev, rt_off_t pos, const void *buf, rt_size_t count)
{
    const uint8_t *s=buf;
    for (size_t i=0;i<count;i++) {
        while (!(UART_SR & 0x80u)) {}
        UART_DR=s[i];
    }
    return count;
}
static rt_ssize_t uart_read(rt_device_t dev, rt_off_t pos, void *buf, rt_size_t count)
{
    if (!count || !(UART_SR & 0x20u)) return 0;
    *(uint8_t *)buf=(uint8_t)UART_DR;
    return 1;
}
void SysTick_Handler(void)
{
    rt_interrupt_enter();
    rt_tick_increase();
    if ((UART_SR & 0x20u) && uart.rx_indicate)
        uart.rx_indicate(&uart,1);
    rt_interrupt_leave();
}
/* Idle the virtual Cortex-M4 until SysTick (or another interrupt) wakes it.
 * The hook does not call a blocking RT-Thread API or change the tick source.
 */
static void sim_idle_wait(void)
{
    __asm volatile("dsb\nwfi\nisb" ::: "memory");
}

static int sim_idle_init(void)
{
    return rt_thread_idle_sethook(sim_idle_wait);
}
INIT_APP_EXPORT(sim_idle_init);

void rt_hw_board_init(void)
{
    rt_system_heap_init(_ebss,(void *)0x20020000u);
    REG(0x40023844u) |= 1u<<4;
    UART_BRR=729;
    UART_CR1=(1u<<13)|(1u<<3)|(1u<<2);
    uart.type=RT_Device_Class_Char;
    uart.write=uart_write;
    uart.read=uart_read;
    rt_device_register(&uart,"uart1",RT_DEVICE_FLAG_RDWR|RT_DEVICE_FLAG_INT_RX|RT_DEVICE_FLAG_STREAM);
    rt_console_set_device("uart1");
    rt_components_board_init();
    REG(0xe000ed20u) |= 0xff000000u;
    /* Studio QEMU 4.2 models the external SysTick reference as 1 MHz.
       This is an emulator setting. A physical board needs its own clock tree. */
    REG(0xe000e014u) = 1000000u/RT_TICK_PER_SECOND-1;
    REG(0xe000e018u) = 0;
    REG(0xe000e010u) = 3; /* TICKINT and ENABLE, external clock */
}
