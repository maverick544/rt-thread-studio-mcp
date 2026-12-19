/* SPDX-License-Identifier: Apache-2.0
 * RT-Thread 5.2.1 standard edition. The queue carries raw readings, never
 * synthetic sensor data. Use the checked hardware profile in board/board.h.
 */
#include <rtthread.h>
#include "board/board.h"
#if defined(RT_USING_NANO) || defined(RT_USING_SMART) || !defined(RT_USING_DEVICE) || !defined(RT_USING_FINSH)
#error "Expected the standard MCU configuration"
#endif

struct sample
{
    rt_uint32_t sequence;
    rt_tick_t tick;
    int raw;
};
static struct rt_messagequeue samples;
static rt_uint8_t storage[256] __attribute__((aligned(RT_ALIGN_SIZE)));
static volatile rt_uint32_t sent, received, gaps, failures;
static volatile int last_adc = -1;

static void producer(void *arg)
{
    RT_UNUSED(arg);
    rt_uint32_t sequence = 0;
    while (1)
    {
        struct sample item = {++sequence, rt_tick_get(), board_adc_read()};
        if (item.raw == -2) ++failures;
        ++sent;
        if (rt_mq_send(&samples, &item, sizeof(item)) != RT_EOK)
        {
            --sent;
            ++failures;
        }
        rt_thread_mdelay(200);
    }
}

#ifdef LED_PIN
static void blink(void *arg)
{
    RT_UNUSED(arg);
    int state = 0;
    while (1)
    {
        rt_thread_mdelay(LED_HALF_MS);
        state = !state;
        board_led(state);
    }
}
#endif

static void heartbeat(void)
{
    rt_enter_critical();
    rt_uint32_t s = sent, r = received, g = gaps, f = failures;
    int adc = last_adc;
    rt_exit_critical();
    rt_kprintf("board tick=%lu sent=%lu received=%lu gaps=%lu errors=%lu adc=%d\n",
               (unsigned long)rt_tick_get(), (unsigned long)s, (unsigned long)r,
               (unsigned long)g, (unsigned long)f, adc);
}

static int stats(int argc, char **argv)
{
    RT_UNUSED(argc);
    RT_UNUSED(argv);
    heartbeat();
    return 0;
}
MSH_CMD_EXPORT(stats, show queue counters and latest ADC value);

static int hw_status(int argc, char **argv)
{
    RT_UNUSED(argc);
    RT_UNUSED(argv);
    rt_kprintf("project=%s chip=" BOARD_CHIP " clock=%lu uart_drops=%lu\n",
               BOARD_PROJECT, (unsigned long)SystemCoreClock, (unsigned long)board_uart_drops);
    heartbeat();
    return 0;
}
MSH_CMD_EXPORT(hw_status, show configured clock and application counters);

int main(void)
{
    rt_kprintf("%s | " BOARD_CHIP " | %lu Hz\n", BOARD_PROJECT, (unsigned long)SystemCoreClock);
    if (rt_mq_init(&samples, "samples", storage, sizeof(struct sample),
                   sizeof(storage), RT_IPC_FLAG_FIFO) != RT_EOK)
        board_stop(12);
    rt_thread_t worker = rt_thread_create("sample", producer, RT_NULL, 1536, 12, 10);
    if (!worker || rt_thread_startup(worker) != RT_EOK)
        board_stop(13);
#ifdef LED_PIN
    rt_thread_t lamp = rt_thread_create("blink", blink, RT_NULL, 1024, 14, 10);
    if (!lamp || rt_thread_startup(lamp) != RT_EOK)
        board_stop(14);
#endif
    rt_uint32_t last = 0;
    while (1)
    {
        struct sample item;
        if (rt_mq_recv(&samples, &item, sizeof(item), RT_WAITING_FOREVER) != (rt_ssize_t)sizeof(item))
            board_stop(15);
        if (item.sequence != last + 1u) ++gaps;
        last = item.sequence;
        last_adc = item.raw;
        if (++received % 5u == 1u) heartbeat();
    }
}
