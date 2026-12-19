/* RT-Thread standard edition | message queue demonstration for simulation.
 * All data originates from the kernel clock, with no simulated sensor claims.
 * SPDX-License-Identifier: Apache-2.0
 */
#include <rtthread.h>
#if defined(RT_USING_NANO) || defined(RT_USING_SMART) || !defined(RT_USING_DEVICE) || !defined(RT_USING_FINSH)
#error "Expected the standard MCU configuration"
#endif
struct sample { rt_uint32_t seq; rt_tick_t tick; };
static struct rt_messagequeue samples;
static rt_uint8_t queue_pool[192] __attribute__((aligned(RT_ALIGN_SIZE)));
static volatile rt_uint32_t sent, received, gaps, failures;
static void producer(void *arg)
{
    RT_UNUSED(arg);
    rt_uint32_t sequence = 0;
    while (1)
    {
        struct sample item = {++sequence, rt_tick_get()};
        if (rt_mq_send(&samples, &item, sizeof(item)) == RT_EOK)
            ++sent;
        else
            ++failures;
        rt_thread_mdelay(200);
    }
}
static int stats(int argc, char **argv)
{
    RT_UNUSED(argc);
    RT_UNUSED(argv);
    rt_enter_critical();
    rt_uint32_t s=sent, r=received, g=gaps, f=failures;
    rt_exit_critical();
    rt_kprintf("sent=%lu received=%lu gaps=%lu errors=%lu\n",
        (unsigned long)s, (unsigned long)r, (unsigned long)g, (unsigned long)f);
    return 0;
}
MSH_CMD_EXPORT(stats, show the queue test counters);
int main(void)
{
    rt_kprintf("RTT_QueueDemo | STM32F407 | simulation only\n");
    if (rt_mq_init(&samples, "samples", queue_pool, sizeof(struct sample),
                   sizeof(queue_pool), RT_IPC_FLAG_FIFO) != RT_EOK) return -1;
    rt_thread_t thread = rt_thread_create("stamp", producer, RT_NULL, 1024, 12, 10);
    if (!thread || rt_thread_startup(thread) != RT_EOK) return -1;
    rt_uint32_t last = 0;
    while (1)
    {
        struct sample item;
        if (rt_mq_recv(&samples, &item, sizeof(item), RT_WAITING_FOREVER) != (rt_ssize_t)sizeof(item))
        {
            ++failures;
            continue;
        }
        if (item.seq != last+1) ++gaps;
        last=item.seq;
        if (++received<=4)
            rt_kprintf("stamp -> samples -> main | seq=%lu tick=%lu\n",
                       (unsigned long)item.seq,(unsigned long)item.tick);
    }
}
