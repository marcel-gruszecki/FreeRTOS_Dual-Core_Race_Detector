// Sample dual-core FreeRTOS input for analyzer.py: task_1 (core 0) and
// task_2 (core 1) write to shared variable X under two different mutexes
// (no common lock protects it) and to Y with no locking at all, so both
// variables should be flagged as racy by the generated report.
#include <stdio.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/semphr.h"

volatile int X = 0;
volatile int Y = 0;
SemaphoreHandle_t M1 = NULL;
SemaphoreHandle_t M2 = NULL;

void task_1(void *pvParameters) {
    if (xSemaphoreTake(M1, portMAX_DELAY) == pdTRUE) {
        X = 1;
        xSemaphoreGive(M1);
    }
    Y = 1;
    vTaskDelete(NULL);
}
void task_2(void *pvParameters) {
    if (xSemaphoreTake(M2, portMAX_DELAY) == pdTRUE) {
        X = 2;
        xSemaphoreGive(M2);
    }
    Y = 2;
    vTaskDelete(NULL);
}
void app_main(void) {
    M1 = xSemaphoreCreateMutex();
    xTaskCreatePinnedToCore(task_1, "T1", 2048, NULL, 5, NULL, 0);
    xTaskCreatePinnedToCore(task_2, "T2", 2048, NULL, 5, NULL, 1);
}
