#include <Wire.h>                     // 包含Wire(I2C)通讯库 Include Wire library
#include <IRremote.hpp>               // 包含IRremote库 Include IRremote library
#include <Adafruit_NeoPixel.h>        // 包含Adafruit NeoPixel库 Include Adafruit NeoPixel library
#include <Adafruit_PWMServoDriver.h>  // 包含Adafruit PWMServoDriver库 Include Adafruit PWMServoDriver library

// 定义红外接收引脚 Define IR receiver pins
#define IR_RECEIVE_PIN A3

// 定义电机控制引脚 Define motor control pins
#define Motor_L1_F_PIN 11  // 控制小车左前方电机前进 Control the motor on the left front of the car
#define Motor_L1_B_PIN 10  // 控制小车左前方电机后退 Control the motor back on the left front of the car
#define Motor_L2_F_PIN 8   // 控制小车左后方电机前进 Control car left rear motor forward
#define Motor_L2_B_PIN 9   // 控制小车左后方电机后退 Control the car left rear motor back
#define Motor_R1_F_PIN 13  // 控制小车右前方电机前进 Control the right front motor of the car to move forward
#define Motor_R1_B_PIN 12  // 控制小车右前方电机后退 Control the motor back on the right front of the car
#define Motor_R2_F_PIN 14  // 控制小车右后方电机前进 Control car right rear motor forward
#define Motor_R2_B_PIN 15  // 控制小车右后方电机后退 Control car right rear motor back

// 控制LOGO对应的LED引脚 Control LED pins
#define LED_PIN 7

// 定义底层驱动芯片参数 Bottom-layer driver chip related parameters
#define Bottom_Layer_Driver_ADDR 0x40

// 定义PWM频率 Define PWM frequency
#define PWM_FREQUENCY 50

// 定义RGB控制引脚和数量 Define RGB control pins and quantity
#define RGB_PIN 6
#define RGB_NUM 1

// 定义蜂鸣器控制引脚 Define BUZZER control pins
#define BUZZER_PIN 10

// 定义按键引脚和控制状态 Define pin and key(button) states
#define KEY_PIN 7
#define Press_KEY 0
#define Release_KEY 1

// 定义舵机相关参数 Define servo related parameters
#define SERVO_MIN_PULSE_WIDTH 500
#define SERVO_MAX_PULSE_WIDTH 2500
#define SERVO_PULSE_WIDTH_CYCLE 20000
#define SERVO_MIN_ANGLE 0
#define SERVO_MAX_ANGLE 180

// 定义舵机控制引脚 Define the servos control pin
#define Servo1_PIN 0
#define Servo2_PIN 1
#define Servo3_PIN 2
#define Servo4_PIN 3

unsigned int uCurCarState = 0;
unsigned int uPreCarState = 0;
unsigned int uCurServoAngle = 90;

// ---- 本项目固件 v2：带时长的脉冲、超时停车、超声波急停 ----
// 指令 $<动作>,<毫秒>,<速度>,0#：毫秒>0 时到点自动停车；速度>0 时覆盖默认速度。手机 APP 发的是 0，行为不变。
// $W<毫秒># 设置超时停车（0 关闭，默认关闭以兼容手机 APP）；$U<厘米># 设置前进急停距离（0 关闭）。
#define TRIG_PIN 11  // 原理图 J15：TRIG=D11，ECHO=D12
#define ECHO_PIN 12
unsigned long ulPulseUntil = 0;   // 脉冲结束时刻，0 表示持续运动
unsigned long ulLastCmdMs = 0;    // 最近一次收到运动指令的时刻
unsigned int uWatchdogMs = 0;     // 超时停车
unsigned int uEstopCm = 15;       // 前进急停距离
int iCmdSpeed = 0;                // 本条指令的速度，0 表示用默认 iCarSpeed
int iPreSpeed = 0;
unsigned long ulLastSonarMs = 0;
bool bForwardBlocked = false;     // 急停后禁止继续前进，直到收到非前进指令
// v3：避障巡航（方案 D，docs/NAVIGATION_PLAN.md §12）。$M<速度># 开始 / 心跳，$M0# 或任何运动指令退出。
//   直走 → 超声波前方近：后退、左转 45° 测、右转 90° 测、转向更空的一边
//        → 车底红外压到胶带（虚拟墙）：后退、往没压线的一侧转 100°~160°
//   电脑发 $N# = 马上按「前方有障碍」处理（画面不动 = 顶在超声波没听到的东西上）
// 转角按速度 75 时约 213°/s 换算成时长。
#define L_TRACK_PIN A2            // 三路巡线红外（官方例程 09.Track_Print 的接法）
#define M_TRACK_PIN A1
#define R_TRACK_PIN A0
#define CRUISE_AVOID_CM 20        // 前方小于它就避障
#define CRUISE_PROBE_MS 210       // 试探转角约 45°
#define CRUISE_BACK_MS 300        // 避障前后退（约 5 cm）
#define CRUISE_SETTLE_MS 150      // 转完停稳再测距
#define WALL_TURN_MIN_MS 470      // 压线后转 100°~160°
#define WALL_TURN_MAX_MS 750
int iCruiseSpeed = 0;             // 0 = 不在巡航
uint8_t uCruisePhase = 0;         // 0 直走 / 1 后退 / 2~5 左右试探 / 6 转向 / 7 压线后退 / 8 压线转开
unsigned long ulPhaseUntil = 0;
float fLeftCm = 0;
uint8_t uWallSide = 0;            // 压线的传感器：1 左 2 中 4 右（按位）
int iWallDelta = 150;             // 读数和起点地面相差这么多 = 压到胶带（0 关闭虚拟墙）
int iFloorBase[3] = {0, 0, 0};    // 巡航开始时读的地面基准（车放在范围里面）
unsigned int uAvoids = 0, uWallHits = 0;
unsigned int uReportMs = 0;       // 每隔这么久从串口打印一行读数（0 关闭）
unsigned long ulLastReportMs = 0;

// ---- 固件 v2：到达闸门与板载声光（$A / $L / $S） ----
// $A<厘米>#：电脑在「靠近」阶段开启；前进时超声波读数小于它就停车、锁住前进并播放「到达」灯语。$A0# 关闭并解锁。
// 只有开启闸门时才会响警笛；平时的保护停车（$U 急停、超时、丢目标）不会触发到达提示（D-007）。
// $L<n>#：0 关 / 1 搜索 / 2 发现 / 3 靠近 / 4 到达 / 5 保护停车。$S0# 静音，$S1# 恢复声音。
// 蜂鸣器在 D10 = Timer1 的 OC1B，用硬件定时器出方波（不能用 tone()：红外库占用 Timer2）。
enum LightPattern { L_OFF, L_SEARCH, L_FOUND, L_APPROACH, L_ARRIVED, L_STOPPED };
unsigned int uArriveCm = 0;
bool bArrived = false;
uint8_t uPattern = L_OFF;
unsigned long ulPatternStart = 0;
unsigned long ulLastLightMs = 0;
uint32_t ulLastColor = 1;         // 1 不是有效颜色，保证第一次刷新
int iLastLogo = -1;
unsigned int uLastHz = 0;
bool bMuted = true;              // 默认静音：只亮灯不响，控制台里可以打开声音（$S1#）
// v3：音量 1~10（$S<n>#），按方波占空比调：1 = 1%（最小），10 = 50%（原来的满音量）
uint8_t uVolume = 1;
// 外接喇叭（并在板载蜂鸣器两脚上，共用 Q1 三极管，docs/HARDWARE_PROTOCOL.md §1）：
// 1 = 装了喇叭：占空比上限 20%（喇叭只有 4~8 Ω，峰值电流大，占空比越大平均电流越大），警笛换成喇叭好听的低音
// 0 = 只有板载蜂鸣器（原来的表和频率）
#define SPEAKER_INSTALLED 0  // 2026-11-30 用户决定先不装喇叭
#if SPEAKER_INSTALLED
const uint8_t VOLUME_DUTY[11] = {0, 1, 2, 3, 4, 6, 8, 10, 13, 16, 20};
#define SIREN_LOW_HZ 650          // 救护车两音警笛（喇叭在 0.5~2 kHz 响而不刺耳）
#define SIREN_HIGH_HZ 950
#define FOUND_HZ 1200
#else
const uint8_t VOLUME_DUTY[11] = {0, 1, 2, 4, 7, 10, 15, 20, 30, 40, 50};
#define SIREN_LOW_HZ 900          // 两音警笛的高低音；小蜂鸣器在 1~3 kHz 更响
#define SIREN_HIGH_HZ 1300
#define FOUND_HZ 1800
#endif
unsigned int uPreServoAngle = 0;

// ---- 固件 v4（2026-12-06）：WiFi 模式里同时收红外遥控 ----
// 原来开机按键二选一（白灯 WiFi / 红灯红外），红外模式下电脑转不了摄像头、停不了车。现在 WiFi 模式也收红外：
//   方向键按住就走（遥控器按住时约 110 ms 重发一次），松手 IR_HOLD_MS 内停；电源键停车；+ / - 调速度；
//   4 / 6 转摄像头 15°，5 回 90°。电脑的运动指令（摇杆、自动任务）一到，红外的动作立刻让位。
// $K0# 关红外（控制台在急停、自动任务进行中时发），$K1# 打开；开机默认打开（WiFi 断了也能用遥控器开回来）。
#define IR_HOLD_MS 300
bool bIrEnabled = true;
unsigned long ulIrUntil = 0;      // 红外按住的动作到这个时刻停（0 = 没有红外动作）
void pollIR(unsigned long now);

// 定义数据，如数组，标志位等 Define data such as arrays, flag bits, etc
#define BUFFER_SIZE 20
volatile uint8_t Rx_Index = 0;
volatile uint8_t Data_Flag = 0;
char* Data_Array[BUFFER_SIZE];
char Data_Servo[BUFFER_SIZE];

int DataArraySize = 0;

// 定义红外键值对应的红外数据 Define the value corresponding to the infrared remote control key
const uint8_t Power = 0x00;
const uint8_t RGB_Light = 0x40;
const uint8_t Buzzer = 0xA0;
const uint8_t CarForward = 0x80;
const uint8_t CarBackward = 0x90;
const uint8_t CarLeft = 0x20;
const uint8_t CarRight = 0x60;
const uint8_t CarLeftSpin = 0x10;
const uint8_t CarRightSpin = 0x50;
const uint8_t Add = 0x30;
const uint8_t Sub = 0x70;
const uint8_t Number_0 = 0xB0;
const uint8_t Number_1 = 0x08;
const uint8_t Number_2 = 0x88;
const uint8_t Number_3 = 0x48;
const uint8_t Number_4 = 0x28;
const uint8_t Number_5 = 0xA8;
const uint8_t Number_6 = 0x68;
const uint8_t Number_7 = 0x18;
const uint8_t Number_8 = 0x98;
const uint8_t Number_9 = 0x58;

int iCarSpeed = 75;
unsigned int uRgbState = 0;
int Car_Mode = 0;
unsigned int KEY_Value = 0;

// 枚举全向小车的常见运动方式 Enumerate the common movement modes of omnidirectional cars
enum OmniDirectionalCar {
  STOP,
  FORWARD,
  BACKWARD,
  LEFT,
  RIGHT,
  LEFT_ROTATE,
  RIGHT_ROTATE,
  LEFT_FORWARD,
  RIGHT_BACKWARD,
  RIGHT_FORWARD,
  LEFT_BACKWARD,
};

// 枚举常见颜色 Enumerate common colors
enum ColorType {
  BLACK,
  RED,
  GREEN,
  BLUE,
  YELLOW,
  MAGENTA,
  CYAN,
  WHITE,
};

// 枚举小车遥控功能模式 Enumerate car mode
enum CarMode {
  WIFI_Control_Car,
  IR_Control_Car,
};

// 创建Adafruit_PWMServoDriver类的实例 Create an instance of the Adafruit_PWMServoDriver class
Adafruit_PWMServoDriver pwm = Adafruit_PWMServoDriver(Bottom_Layer_Driver_ADDR);
// 创建Adafruit_NeoPixel类的实例 Create an instance of the Adafruit_NeoPixel class
Adafruit_NeoPixel RGB = Adafruit_NeoPixel(RGB_NUM, RGB_PIN, NEO_GRB + NEO_KHZ800);

uint8_t getIRValue();                                                                          // 获取红外键值数据 Get infrared key value data
void setRGBColor(ColorType color);                                                             // 设置RGB显示 Set the color of the RGB display
void setCarMove(uint8_t Movement, int Speed);                                                  // 设置小车运动方式和速度 Set the car movement mode and speed
void setMotorSpeed(uint16_t motor_forward_pin, uint16_t motor_backward_pin, int motor_speed);  // 设置单个电机速度 Setting the Motor Speed
void setBuzzerSound();                                                                         // 设置蜂鸣器声音 Set buzzer sound
void setLogoBreath(unsigned int delayTime, unsigned int increment);                            // 设置Logo呼吸效果 Set the Logo breathing effect
void IR_Control(uint8_t IrValue);                                                              // 红外遥控小车 Infrared control car
int getKeyState(uint8_t pin);                                                                  // 获取按键状态 Get key(button) status
char* recData();                                                                               // 接收指定格式的数据 Receives data in the specified format
void splitDataAndSave(char* dataBuffer, char** dataArray, int& dataArraySize);                 // 将数据分离到一个新的数组中 Separate the data into a new array
void parseSerialData(char* dataBuffer);                                                        // 处理后解析串口数据Parse the serial port data after processing
void setServoAngle(uint8_t servoPin, int angle);                                               // 设置舵机旋转角度 Set the servo rotation angle
void WiFi_Control();                                                                           // WiFi遥控小车 WiFi control car function
void set_Car_Mode();                                                                           // 设置小车遥控模式 Set the car remote control mode
float getDistanceCm();                                                                         // v2：超声波测距
void updateCruise(unsigned long now);                                                          // v3：避障巡航
void reportSensors(unsigned long now);                                                         // v3：打印读数
void buzzerTone(unsigned int hz);                                                              // v2：蜂鸣器硬件方波
void setLightPattern(uint8_t p);                                                               // v2：切换灯语
void updateLights();                                                                           // v2：灯语动画

void setup() {
  Serial.begin(115200);                                   // 初始化I2C通讯 Initialize I2C communication
  IrReceiver.begin(IR_RECEIVE_PIN, ENABLE_LED_FEEDBACK);  // 初始化红外接收器 Initialize the infrared receiver
  pinMode(TRIG_PIN, OUTPUT);  // v2：超声波
  pinMode(ECHO_PIN, INPUT);
  pinMode(BUZZER_PIN, OUTPUT);                            // 设置蜂鸣器引脚输出模式 Set the buzzer pin output mode
  Wire.begin();                                           // 初始化I2C通讯 Initialize I2C communication
  delay(1000);                                            // 如果小车功能异常，可以增加这个延时 If the function is abnormal, you can increase the delay
  pwm.begin();                                            // PWM初始化 Initialize the Pulse Width Modulation (PWM) library
  pwm.setPWMFreq(PWM_FREQUENCY);                          // 设置PWM频率 Set the PWM frequency
  RGB.begin();                                            // 初始化RGB Initialize RGB
  RGB.show();                                             // 刷新RGB显示 Refresh RGB display
  setCarMove(STOP, 0);                                    // 设置小车停止状态 Set the car to stop state
  set_Car_Mode();                                         // 设置小车遥控模式 Set the car remote control mode
  setLogoBreath(10, 25);                                  // 设置Logo呼吸效果 Set the Logo breathing effect
  setRGBColor(BLACK);                                     // 关闭RGB显示 Turn off RGB display
}

void loop() {
  // 根据开机初始化选择的遥控模式进行控制 Control according to the remote control mode selected during boot initialization
  switch (Car_Mode) {
    case WIFI_Control_Car:
      WiFi_Control();
      break;
    case IR_Control_Car:
      IR_Control(getIRValue());
      break;
  }
}

/**
 * @brief 获取红外键值数据 Get infrared key value data
 * @param 无 None
 * @retval 红外键值数据 Infrared key value
 */
uint8_t getIRValue() {
  if (IrReceiver.decode()) {
    uint8_t IR_Value = bitreverseOneByte(IrReceiver.decodedIRData.command);
    // Serial.println(IR_Value, HEX);
    IrReceiver.resume();
    return IR_Value;
  }
  return 0xFF;
}

/**
 * @brief 设置单个电机速度 Setting the Motor Speed
 * @param motor_forward_pin: 控制电机前进引脚 Control the motor forward pin
 * @param motor_backward_pin: 控制电机后退引脚 Control the motor backward pin
 * @param motor_speed: 设置电机速度 Setting the Motor Speed
 * @retval 无 None
 */
void setMotorSpeed(uint16_t motor_forward_pin, uint16_t motor_backward_pin, int motor_speed) {
  motor_speed = map(motor_speed, -255, 255, -4095, 4095);
  if (motor_speed >= 0) {
    pwm.setPWM(motor_forward_pin, 0, motor_speed);
    pwm.setPWM(motor_backward_pin, 0, 0);
  } else if (motor_speed < 0) {
    pwm.setPWM(motor_forward_pin, 0, 0);
    pwm.setPWM(motor_backward_pin, 0, -(motor_speed));
  }
}

/**
 * @brief 设置小车运动方式和速度 Set the car movement mode and speed
 * @param Movement: 小车运动方式 Car movement
 * @param Speed: 小车运动速度 Car speed
 * @retval 无 None
 */
void setCarMove(uint8_t Movement, int Speed) {
  switch (Movement) {
    case STOP:
      setMotorSpeed(Motor_L1_F_PIN, Motor_L1_B_PIN, 0);
      setMotorSpeed(Motor_L2_F_PIN, Motor_L2_B_PIN, 0);
      setMotorSpeed(Motor_R1_F_PIN, Motor_R1_B_PIN, 0);
      setMotorSpeed(Motor_R2_F_PIN, Motor_R2_B_PIN, 0);
      break;
    case FORWARD:
      setMotorSpeed(Motor_L1_F_PIN, Motor_L1_B_PIN, Speed);
      setMotorSpeed(Motor_L2_F_PIN, Motor_L2_B_PIN, Speed);
      setMotorSpeed(Motor_R1_F_PIN, Motor_R1_B_PIN, Speed);
      setMotorSpeed(Motor_R2_F_PIN, Motor_R2_B_PIN, Speed);
      break;
    case BACKWARD:
      setMotorSpeed(Motor_L1_F_PIN, Motor_L1_B_PIN, -Speed);
      setMotorSpeed(Motor_L2_F_PIN, Motor_L2_B_PIN, -Speed);
      setMotorSpeed(Motor_R1_F_PIN, Motor_R1_B_PIN, -Speed);
      setMotorSpeed(Motor_R2_F_PIN, Motor_R2_B_PIN, -Speed);
      break;
    case LEFT:
      setMotorSpeed(Motor_L1_F_PIN, Motor_L1_B_PIN, -Speed);
      setMotorSpeed(Motor_L2_F_PIN, Motor_L2_B_PIN, Speed);
      setMotorSpeed(Motor_R1_F_PIN, Motor_R1_B_PIN, Speed);
      setMotorSpeed(Motor_R2_F_PIN, Motor_R2_B_PIN, -Speed);
      break;
    case RIGHT:
      setMotorSpeed(Motor_L1_F_PIN, Motor_L1_B_PIN, Speed);
      setMotorSpeed(Motor_L2_F_PIN, Motor_L2_B_PIN, -Speed);
      setMotorSpeed(Motor_R1_F_PIN, Motor_R1_B_PIN, -Speed);
      setMotorSpeed(Motor_R2_F_PIN, Motor_R2_B_PIN, Speed);
      break;
    case LEFT_ROTATE:
      setMotorSpeed(Motor_L1_F_PIN, Motor_L1_B_PIN, -Speed);
      setMotorSpeed(Motor_L2_F_PIN, Motor_L2_B_PIN, -Speed);
      setMotorSpeed(Motor_R1_F_PIN, Motor_R1_B_PIN, Speed);
      setMotorSpeed(Motor_R2_F_PIN, Motor_R2_B_PIN, Speed);
      break;
    case RIGHT_ROTATE:
      setMotorSpeed(Motor_L1_F_PIN, Motor_L1_B_PIN, Speed);
      setMotorSpeed(Motor_L2_F_PIN, Motor_L2_B_PIN, Speed);
      setMotorSpeed(Motor_R1_F_PIN, Motor_R1_B_PIN, -Speed);
      setMotorSpeed(Motor_R2_F_PIN, Motor_R2_B_PIN, -Speed);
      break;
    // case LEFT_FORWARD:
    //   setMotorSpeed(Motor_L1_F_PIN, Motor_L1_B_PIN, 0);
    //   setMotorSpeed(Motor_L2_F_PIN, Motor_L2_B_PIN, Speed);
    //   setMotorSpeed(Motor_R1_F_PIN, Motor_R1_B_PIN, Speed);
    //   setMotorSpeed(Motor_R2_F_PIN, Motor_R2_B_PIN, 0);
    //   break;
    // case RIGHT_BACKWARD:
    //   setMotorSpeed(Motor_L1_F_PIN, Motor_L1_B_PIN, 0);
    //   setMotorSpeed(Motor_L2_F_PIN, Motor_L2_B_PIN, -Speed);
    //   setMotorSpeed(Motor_R1_F_PIN, Motor_R1_B_PIN, -Speed);
    //   setMotorSpeed(Motor_R2_F_PIN, Motor_R2_B_PIN, 0);
    //   break;
    // case RIGHT_FORWARD:
    //   setMotorSpeed(Motor_L1_F_PIN, Motor_L1_B_PIN, Speed);
    //   setMotorSpeed(Motor_L2_F_PIN, Motor_L2_B_PIN, 0);
    //   setMotorSpeed(Motor_R1_F_PIN, Motor_R1_B_PIN, 0);
    //   setMotorSpeed(Motor_R2_F_PIN, Motor_R2_B_PIN, Speed);
    //   break;
    // case LEFT_BACKWARD:
    //   setMotorSpeed(Motor_L1_F_PIN, Motor_L1_B_PIN, -Speed);
    //   setMotorSpeed(Motor_L2_F_PIN, Motor_L2_B_PIN, 0);
    //   setMotorSpeed(Motor_R1_F_PIN, Motor_R1_B_PIN, 0);
    //   setMotorSpeed(Motor_R2_F_PIN, Motor_R2_B_PIN, -Speed);
    //   break;
    default:
      setMotorSpeed(Motor_L1_F_PIN, Motor_L1_B_PIN, 0);
      setMotorSpeed(Motor_L2_F_PIN, Motor_L2_B_PIN, 0);
      setMotorSpeed(Motor_R1_F_PIN, Motor_R1_B_PIN, 0);
      setMotorSpeed(Motor_R2_F_PIN, Motor_R2_B_PIN, 0);
      break;
  }
}

/**
 * @brief 设置RGB显示的颜色 Set RGB display color
 * @param color: 显示的颜色 Set the color
 * @retval 无 None
 */
void setRGBColor(ColorType color) {
  switch (color) {
    case RED:
      RGB.setPixelColor(0, RGB.Color(255, 0, 0));
      RGB.show();
      break;
    case GREEN:
      RGB.setPixelColor(0, RGB.Color(0, 255, 0));
      RGB.show();
      break;
    case BLUE:
      RGB.setPixelColor(0, RGB.Color(0, 0, 255));
      RGB.show();
      break;
    case YELLOW:
      RGB.setPixelColor(0, RGB.Color(255, 255, 0));
      RGB.show();
      break;
    case MAGENTA:
      RGB.setPixelColor(0, RGB.Color(255, 0, 255));
      RGB.show();
      break;
    case CYAN:
      RGB.setPixelColor(0, RGB.Color(0, 255, 255));
      RGB.show();
      break;
    case WHITE:
      RGB.setPixelColor(0, RGB.Color(255, 255, 255));
      RGB.show();
      break;
    default:
      RGB.setPixelColor(0, RGB.Color(0, 0, 0));
      RGB.show();
      break;
  }
}

/**
 * @brief 设置蜂鸣器声音 Set buzzer sound
 * @param 无 None
 * @retval 无 None
 */
void setBuzzerSound() {
  if (bMuted) return;  // v2：静音时遥控器/按键也不响
  for (int i = 0; i < 50; i++) {
    digitalWrite(BUZZER_PIN, HIGH);
    delay(1);
    digitalWrite(BUZZER_PIN, LOW);
    delay(1);
  }
}

/**
 * @brief 设置Logo呼吸效果 Set the Logo breathing effect
 * @param delayTime: 延时时间 Delay time
 * @param increment: 亮度递增数字 Brightness variation
 * @retval 无 None
 */
void setLogoBreath(unsigned int delayTime, unsigned int increment) {
  for (int Brightness = 0; Brightness <= 4095; Brightness += increment) {
    pwm.setPWM(LED_PIN, 0, Brightness);
    delay(delayTime);
  }
  for (int Brightness = 4095; Brightness >= 0; Brightness -= increment) {
    pwm.setPWM(LED_PIN, 0, Brightness);
    delay(delayTime);
  }
}

/**
 * @brief 红外遥控小车 Infrared control car
 * @param IrValue: 红外遥控器解析的键值 Infrared remote control key value
 * @retval 无 None
 */
void IR_Control(uint8_t IrValue) {
  switch (IrValue) {
    case Power:
      setCarMove(STOP, 0);
      setRGBColor(BLACK);
      break;
    case RGB_Light:
      uRgbState++;
      uRgbState = uRgbState % 8;
      setRGBColor(uRgbState);
      break;
    case Buzzer:
      setBuzzerSound();
      break;
    case CarForward:
      setCarMove(FORWARD, iCarSpeed);
      delay(150);
      setCarMove(STOP, 0);
      break;
    case CarBackward:
      setCarMove(BACKWARD, iCarSpeed);
      delay(150);
      setCarMove(STOP, 0);
      break;
    case CarLeft:
      setCarMove(LEFT, iCarSpeed);
      delay(150);
      setCarMove(STOP, 0);
      break;
    case CarRight:
      setCarMove(RIGHT, iCarSpeed);
      delay(150);
      setCarMove(STOP, 0);
      break;
    case CarLeftSpin:
      setCarMove(LEFT_ROTATE, iCarSpeed);
      delay(150);
      setCarMove(STOP, 0);
      break;
    case CarRightSpin:
      setCarMove(RIGHT_ROTATE, iCarSpeed);
      delay(150);
      setCarMove(STOP, 0);
      break;
    case Add:
      if (iCarSpeed > 255) {
        iCarSpeed = 200;
      } else if (iCarSpeed < 50) {
        iCarSpeed = 50;
      } else {
        iCarSpeed += 15;
      }
      break;
    case Sub:
      if (iCarSpeed > 255) {
        iCarSpeed = 200;
      } else if (iCarSpeed < 50) {
        iCarSpeed = 50;
      } else {
        iCarSpeed -= 15;
      }
      break;
    case Number_0: Serial.println("Number_0"); break;
    case Number_1: Serial.println("Number_1"); break;
    case Number_2: Serial.println("Number_2"); break;
    case Number_3: Serial.println("Number_3"); break;
    case Number_4: Serial.println("Number_4"); break;
    case Number_5: Serial.println("Number_5"); break;
    case Number_6: Serial.println("Number_6"); break;
    case Number_7: Serial.println("Number_7"); break;
    case Number_8: Serial.println("Number_8"); break;
    case Number_9: Serial.println("Number_9"); break;
    default: break;
  }
}

/**
 * @brief 接收指定格式的数据 Receives data in the specified format
 * @param 无 None
 * @retval 接收指定数据 Received specified data
 */
char* recData() {
  static char Data_Buffer[BUFFER_SIZE];
  static char Rx_Buffer[BUFFER_SIZE];

  if (Serial.available() > 0) {
    char SerialData = Serial.read();
    if (SerialData == '$') {
      memset(Rx_Buffer, 0, sizeof(Rx_Buffer));
      memset(Data_Buffer, 0, sizeof(Data_Buffer));
      Data_Flag = 1;
      Rx_Index = 0;
    } else if (Data_Flag == 1 && SerialData == '#') {
      if (Rx_Index < BUFFER_SIZE) {
        memcpy(Data_Buffer, Rx_Buffer, Rx_Index);
        memset(Rx_Buffer, 0, sizeof(Rx_Buffer));
        Rx_Index = 0;
        Data_Flag = 0;
        // Serial.println(Data_Buffer);
        return Data_Buffer;
      } else {
        // Serial.println("Rx_Buffer is full!");
        memset(Rx_Buffer, 0, sizeof(Rx_Buffer));
        Rx_Index = 0;
        Data_Flag = 0;
      }
    } else {
      if (Rx_Index < BUFFER_SIZE) {
        Rx_Buffer[Rx_Index++] = SerialData;
      } else {
        // Serial.println("Rx_Buffer is full!");
        memset(Rx_Buffer, 0, sizeof(Rx_Buffer));
        Rx_Index = 0;
        Data_Flag = 0;
      }
    }
  }
  return nullptr;
}

/**
 * @brief 将数据分离到一个新的数组中 Separate the data into a new array
 * @param dataBuffer: 要分离的数据 The data to be separated
 * @param dataArray: 分离后的数据 The data after separation
 * @param dataArraySize: 分离数据的大小 The size of the separated data
 * @retval 无 None
 */
void splitDataAndSave(char* dataBuffer, char** dataArray, int& dataArraySize) {
  char* token = strtok(dataBuffer, ",");
  int index = 0;
  while (token != NULL) {
    dataArray[index] = token;
    token = strtok(NULL, ",");
    index++;
  }
  dataArraySize = index;
}

/**
 * @brief 处理后解析串口数据 Parse the serial port data after processing
 * @param dataBuffer: 分离后的数据 The data after separation
 * @retval 无 None
 */
void parseSerialData(char* dataBuffer) {
  if (dataBuffer != nullptr) {
    // Serial.println(dataBuffer);
    if (isalpha(dataBuffer[0])) {
      if (dataBuffer[0] == 'B') {
        memcpy(Data_Servo, dataBuffer + 1, 3);
        uCurServoAngle = strtol(Data_Servo, NULL, 10);
      } else if (dataBuffer[0] == 'W') {  // v2：超时停车
        uWatchdogMs = constrain(strtol(dataBuffer + 1, NULL, 10), 0, 5000);
      } else if (dataBuffer[0] == 'U') {  // v2：急停距离
        uEstopCm = constrain(strtol(dataBuffer + 1, NULL, 10), 0, 200);
      } else if (dataBuffer[0] == 'A') {  // v2：到达闸门
        uArriveCm = constrain(strtol(dataBuffer + 1, NULL, 10), 0, 200);
        if (uArriveCm == 0) bArrived = false;
      } else if (dataBuffer[0] == 'L') {  // v2：灯语
        setLightPattern(constrain(strtol(dataBuffer + 1, NULL, 10), 0, 5));
      } else if (dataBuffer[0] == 'S') {  // v2：声音开关
        long v = strtol(dataBuffer + 1, NULL, 10);
        bMuted = v <= 0;
        if (!bMuted) uVolume = constrain(v, 1, 10);
        uLastHz = 0xFFFF;  // 音量变了：下一次刷新重新设定时器
      } else if (dataBuffer[0] == 'M') {  // v3：避障巡航；重发同一条 = 心跳（喂看门狗），$M0# 停
        int v = constrain(strtol(dataBuffer + 1, NULL, 10), 0, 255);
        if (v == 0) {
          if (iCruiseSpeed) uCurCarState = STOP;
        } else if (!iCruiseSpeed) {
          randomSeed(micros());
          iFloorBase[0] = analogRead(L_TRACK_PIN);  // 起点地面当基准：胶带要和它差得够多
          iFloorBase[1] = analogRead(M_TRACK_PIN);
          iFloorBase[2] = analogRead(R_TRACK_PIN);
          uCruisePhase = 0;
          ulPulseUntil = 0;
          bForwardBlocked = false;
          uCurCarState = FORWARD;
        }
        iCruiseSpeed = v;
        iCmdSpeed = v;
        ulIrUntil = 0;  // v4：电脑接手
        ulLastCmdMs = millis();
      } else if (dataBuffer[0] == 'N') {  // v3：电脑说卡住了：马上避障
        if (iCruiseSpeed && uCruisePhase == 0) bForwardBlocked = true;
      } else if (dataBuffer[0] == 'V') {  // v3：虚拟墙灵敏度（0 关闭）
        iWallDelta = constrain(strtol(dataBuffer + 1, NULL, 10), 0, 1023);
      } else if (dataBuffer[0] == 'K') {  // v4：红外遥控开关
        bIrEnabled = strtol(dataBuffer + 1, NULL, 10) != 0;
        if (!bIrEnabled && ulIrUntil) {
          uCurCarState = STOP;
          ulIrUntil = 0;
        }
      } else if (dataBuffer[0] == 'T') {  // v3：读数打印周期
        long v = strtol(dataBuffer + 1, NULL, 10);
        uReportMs = v <= 0 ? 0 : constrain(v, 50, 5000);
      }
      // memcpy(Data_Servo, dataBuffer + 1, 3);
      // uCurServoAngle = strtol(Data_Servo, NULL, 10);
      // Serial.print("Servo angle:");
      // Serial.println(strtol(Data_Servo, NULL, 10));
    } else {
      splitDataAndSave(dataBuffer, Data_Array, DataArraySize);
      // Serial.print("Car state:");
      // Serial.println(strtol(Data_Array[0], NULL, 10));
      uCurCarState = strtol(Data_Array[0], NULL, 10);  // Control the car status
      iCruiseSpeed = 0;  // v3：任何运动指令（包括停车）都退出巡航
      // v2：第 2、3 个字段为脉冲时长和速度（官方 APP 发 0）
      long lMs = DataArraySize > 1 ? strtol(Data_Array[1], NULL, 10) : 0;
      long lSpeed = DataArraySize > 2 ? strtol(Data_Array[2], NULL, 10) : 0;
      lMs = constrain(lMs, 0, 1000);
      ulPulseUntil = lMs > 0 ? millis() + lMs : 0;
      if (ulPulseUntil == 0 && lMs > 0) ulPulseUntil = 1;  // millis 回绕时避免 0 被当成「持续」
      iCmdSpeed = constrain(lSpeed, 0, 255);
      if (uCurCarState != FORWARD) bForwardBlocked = false;
      ulIrUntil = 0;  // v4：电脑的运动指令优先，红外的动作让位
      ulLastCmdMs = millis();
    }
    memset(Data_Servo, 0, sizeof(Data_Servo));
    memset(Data_Array, 0, sizeof(Data_Array));
  }
}

/**
 * @brief 获取按键状态 Get key(button) status
 * @param pin: 按键控制引脚 Control key(button) pins
 * @retval 按键状态 Key(button) Status
 */
int getKeyState(uint8_t pin) {
  if (digitalRead(pin) == LOW) {
    delay(20);
    if (digitalRead(pin) == LOW) {
      while (digitalRead(pin) == LOW)
        ;
      return Press_KEY;
    }
    return Release_KEY;
  } else {
    return Release_KEY;
  }
}

/**
 * @brief 设置舵机旋转角度 Set the servo rotation angle
 * @param servoPin: 舵机控制引脚 Servo control pin
 * @param angle: 舵机旋转角度 Servo rotation angle
 * @retval 无 None
 */
void setServoAngle(uint8_t servoPin, int angle) {
  angle = 180 - angle;
  if (angle > 145) {
    angle = 145;
  }
  if (angle < 35) {
    angle = 35;
  }
  long pulseWidth = map(angle, SERVO_MIN_ANGLE, SERVO_MAX_ANGLE, SERVO_MIN_PULSE_WIDTH, SERVO_MAX_PULSE_WIDTH);
  long PWM_Value = pulseWidth * 4096 / SERVO_PULSE_WIDTH_CYCLE;
  pwm.setPWM(servoPin, 0, PWM_Value);
}

/**
 * @brief WiFi遥控小车 WiFi control car function
 * @param 无 None
 * @retval 无 None
 */
void WiFi_Control() {
  parseSerialData(recData());  // Parse the serial port data after processing
  unsigned long now = millis();
  pollIR(now);  // v4：WiFi 模式也收红外遥控
  bool moving = uCurCarState >= FORWARD && uCurCarState <= RIGHT_ROTATE;
  // v2：脉冲到时停车
  if (ulPulseUntil && (long)(now - ulPulseUntil) >= 0) {
    uCurCarState = STOP;
    ulPulseUntil = 0;
  }
  // v2：超时停车（只针对持续运动；脉冲有自己的结束时刻）
  if (uWatchdogMs && moving && !ulPulseUntil && now - ulLastCmdMs > uWatchdogMs) {
    uCurCarState = STOP;
  }
  // v2：前进时每 60 ms 测一次距离：到达闸门开启且到了设定距离 → 到达；更近 → 急停（pulseIn 最多等 12 ms，约 2 m）
  if ((uEstopCm || uArriveCm) && uCurCarState == FORWARD && now - ulLastSonarMs >= 60) {
    ulLastSonarMs = now;
    float fDist = getDistanceCm();
    if (fDist > 0 && uArriveCm && fDist < uArriveCm && !bArrived) {
      bArrived = true;
      ulPulseUntil = 0;
      setLightPattern(L_ARRIVED);
    } else if (fDist > 0 && fDist < (uArriveCm ? min(uEstopCm, uArriveCm) : uEstopCm)) {
      // v3：到达闸门开着（靠近目标）时，急停距离让位给到达距离：$A10# 才能真的停在 10 cm，
      // 不会先被 15 cm 急停拦下。闸门关着时照常 15 cm 急停。
      bForwardBlocked = true;
      ulPulseUntil = 0;
    }
  }
  if (iCruiseSpeed) updateCruise(now);
  reportSensors(now);
  if ((bForwardBlocked || bArrived) && uCurCarState == FORWARD) {
    uCurCarState = STOP;
  }
  int iSpeed = iCmdSpeed > 0 ? iCmdSpeed : iCarSpeed;
  // Print the car status and control the car
  if (uCurCarState != uPreCarState || iSpeed != iPreSpeed) {
    setCarMove(uCurCarState, iSpeed);
    uPreCarState = uCurCarState;
    iPreSpeed = iSpeed;
  }
  // Print and control the Servo roate angle
  if (uCurServoAngle != uPreServoAngle) {
    setServoAngle(Servo1_PIN, uCurServoAngle);
    uPreServoAngle = uCurServoAngle;
  }
  updateLights();  // v2：灯语动画（不阻塞）
}

/**
 * @brief v2：蜂鸣器硬件方波（Timer1 CTC，OC1B=D10 翻转），hz=0 关闭
 */
void buzzerTone(unsigned int hz) {
  if (hz == uLastHz) return;
  uLastHz = hz;
  if (hz == 0) {
    TCCR1A = 0;
    TCCR1B = 0;
    digitalWrite(BUZZER_PIN, LOW);
    return;
  }
  // v3：快速 PWM（模式 14，TOP=ICR1，8 分频），OC1B 占空比 = 音量；占空比越小越轻
  unsigned int top = (F_CPU / 8UL) / hz - 1;
  TCCR1A = _BV(COM1B1) | _BV(WGM11);
  TCCR1B = _BV(WGM13) | _BV(WGM12) | _BV(CS11);
  ICR1 = top;
  OCR1B = max(1UL, (unsigned long)top * VOLUME_DUTY[uVolume] / 100);
}

/**
 * @brief v2：切换灯语；「到达」在播放中重复收到时不重新开始，避免电脑和固件各触发一次
 */
void setLightPattern(uint8_t p) {
  if (p == L_ARRIVED && uPattern == L_ARRIVED && millis() - ulPatternStart < 6000) return;
  uPattern = p;
  ulPatternStart = millis();
  ulLastLightMs = 0;
}

/**
 * @brief v4：WiFi 模式下的红外遥控（不阻塞）。按住方向键 = 持续运动并续期，松手 IR_HOLD_MS 后停。
 */
void pollIR(unsigned long now) {
  uint8_t v = getIRValue();  // 关着也要读：把收到的码取走
  if (v != 0xFF && bIrEnabled) {
    int m = -1;
    switch (v) {
      case CarForward: m = FORWARD; break;
      case CarBackward: m = BACKWARD; break;
      case CarLeft: m = LEFT; break;
      case CarRight: m = RIGHT; break;
      case CarLeftSpin: m = LEFT_ROTATE; break;
      case CarRightSpin: m = RIGHT_ROTATE; break;
      case Power: m = STOP; break;
      case Add: iCarSpeed = min(iCarSpeed + 15, 255); break;
      case Sub: iCarSpeed = max(iCarSpeed - 15, 50); break;
      case Number_4: uCurServoAngle = min(uCurServoAngle + 15, 145U); break;
      case Number_6: uCurServoAngle = max(uCurServoAngle - 15, 35U); break;
      case Number_5: uCurServoAngle = 90; break;
      default: break;
    }
    if (m >= 0) {
      iCruiseSpeed = 0;  // 红外接手：退出巡航和脉冲，用默认速度 iCarSpeed
      ulPulseUntil = 0;
      iCmdSpeed = 0;
      uCurCarState = m;
      if (m != FORWARD) bForwardBlocked = false;
      bArrived = false;  // 红外只在没有自动任务时开着（$K）：人开车时解开到达锁定，和网页手动一致（D-054）
      uArriveCm = 0;
      ulIrUntil = m == STOP ? 0 : max(now + IR_HOLD_MS, 1UL);
      ulLastCmdMs = now;  // 按住期间不被看门狗当成「电脑断了」
    }
  }
  if (ulIrUntil && (long)(now - ulIrUntil) >= 0) {
    uCurCarState = STOP;
    ulIrUntil = 0;
  }
}

/**
 * @brief v2：每 25 ms 更新一次 RGB、Logo 灯和蜂鸣器
 */
void updateLights() {
  unsigned long ms = millis();
  if (ms - ulLastLightMs < 25) return;
  ulLastLightMs = ms;
  unsigned long t = ms - ulPatternStart;
  uint32_t color = 0;
  int logo = 0;
  unsigned int hz = 0;
  switch (uPattern) {
    case L_SEARCH: {  // 蓝色呼吸（1.2 s 一次，最亮到满亮度），Logo 同步：正在巡检
      unsigned int ph = t % 1200;
      uint8_t b = 20 + (ph < 600 ? ph * 235UL / 600 : (1200 - ph) * 235UL / 600);
      color = RGB.Color(0, 0, b);
      logo = b * 16;
      break;
    }
    case L_FOUND: {  // 黄灯 4 Hz 快闪 1.2 s + 两声短鸣，之后黄灯常亮：发现目标
      bool on = t < 1200 ? (t / 125) % 2 == 0 : true;
      color = on ? RGB.Color(255, 150, 0) : 0;
      logo = on ? 4095 : 0;
      hz = (t < 90 || (t >= 180 && t < 270)) ? FOUND_HZ : 0;
      break;
    }
    case L_APPROACH: {  // 青色 4 Hz 闪，Logo 反相闪：正在靠近（比常亮显眼）
      bool on = (t / 125) % 2 == 0;
      color = on ? RGB.Color(0, 255, 255) : RGB.Color(0, 30, 40);
      logo = on ? 0 : 4095;
      break;
    }
    case L_ARRIVED:  // 红蓝交替 + 两音警笛 3.2 s，之后绿灯常亮：已到达（救护车）
      if (t < 3200) {
        bool red = (t / 200) % 2 == 0;
        color = red ? RGB.Color(255, 0, 0) : RGB.Color(0, 0, 255);
        logo = red ? 4095 : 0;
        hz = (t / 400) % 2 == 0 ? SIREN_LOW_HZ : SIREN_HIGH_HZ;
      } else {
        color = RGB.Color(0, 255, 0);
        logo = 4095;
      }
      break;
    case L_STOPPED:  // 琥珀色慢闪 + 一声低音：保护停车（刻意和「到达」区分）
      color = (t / 500) % 2 == 0 ? RGB.Color(255, 100, 0) : 0;
      logo = (t / 500) % 2 == 0 ? 4095 : 0;
      hz = t < 300 ? 330 : 0;
      break;
    default:
      break;
  }
  if (color != ulLastColor) {
    RGB.setPixelColor(0, color);
    RGB.show();
    ulLastColor = color;
  }
  if (logo != iLastLogo) {
    pwm.setPWM(LED_PIN, 0, logo);
    iLastLogo = logo;
  }
  buzzerTone(bMuted ? 0 : hz);
}

/**
 * @brief v2：超声波测距 Ultrasonic distance (cm)
 * @retval 距离（厘米），没有回波返回 -1
 */
float getDistanceCm() {
  digitalWrite(TRIG_PIN, LOW);
  delayMicroseconds(2);
  digitalWrite(TRIG_PIN, HIGH);
  delayMicroseconds(10);
  digitalWrite(TRIG_PIN, LOW);
  unsigned long ulDuration = pulseIn(ECHO_PIN, HIGH, 12000UL);
  if (ulDuration == 0) return -1;
  return ulDuration * 0.034 / 2;
}

/**
 * @brief 设置小车遥控模式 Set the car remote control mode
 * @param 无 None
 * @retval 无 None
 */
void set_Car_Mode() {
  for (int i = 1; i < 500; i++) {
    if (getKeyState(KEY_PIN) == Press_KEY) {
      KEY_Value++;
      KEY_Value = KEY_Value % 2;
      setBuzzerSound();
    }
    if (KEY_Value == 0) {
      Car_Mode = WIFI_Control_Car;
      setRGBColor(WHITE);
    }
    if (KEY_Value == 1) {
      Car_Mode = IR_Control_Car;
      setRGBColor(RED);
    }
    delay(10);
  }
}

/**
 * @brief v3：车底三路红外里和起点地面差得够多的（压到胶带），按位：1 左 2 中 4 右
 */
uint8_t wallSensors() {
  if (!iWallDelta) return 0;
  int v[3] = {analogRead(L_TRACK_PIN), analogRead(M_TRACK_PIN), analogRead(R_TRACK_PIN)};
  uint8_t bits = 0;
  for (int i = 0; i < 3; i++) {
    if (abs(v[i] - iFloorBase[i]) > iWallDelta) bits |= (1 << i);
  }
  return bits;
}

void cruisePhase(uint8_t phase, uint8_t state, unsigned long now, unsigned long ms) {
  uCruisePhase = phase;
  uCurCarState = state;
  ulPhaseUntil = now + ms;
}

float probeCm() {
  float d = getDistanceCm();
  return d < 0 ? 200 : d;  // 没有回波 = 2 m 内没东西
}

/**
 * @brief v3：避障巡航的一步（不阻塞；看门狗：电脑超过 uWatchdogMs 没发心跳就停车退出）
 */
void updateCruise(unsigned long now) {
  if (uWatchdogMs && now - ulLastCmdMs > uWatchdogMs) {
    iCruiseSpeed = 0;
    uCurCarState = STOP;
    return;
  }
  if (uCruisePhase == 0) {
    uCurCarState = FORWARD;
    uint8_t w = wallSensors();
    if (w) {  // 虚拟墙优先：压线说明已经到边了
      uWallHits++;
      uWallSide = w;
      cruisePhase(7, BACKWARD, now, CRUISE_BACK_MS);
    } else if (bForwardBlocked) {  // 固件急停（$U）或电脑 $N# 先触发了
      bForwardBlocked = false;
      uAvoids++;
      cruisePhase(1, BACKWARD, now, CRUISE_BACK_MS);
    } else if (now - ulLastSonarMs >= 60) {
      ulLastSonarMs = now;
      float d = getDistanceCm();
      if (d > 0 && d < CRUISE_AVOID_CM) {
        uAvoids++;
        cruisePhase(1, BACKWARD, now, CRUISE_BACK_MS);
      }
    }
    return;
  }
  if ((long)(now - ulPhaseUntil) < 0) return;
  switch (uCruisePhase) {
    case 1: cruisePhase(2, LEFT_ROTATE, now, CRUISE_PROBE_MS); break;
    case 2: cruisePhase(3, STOP, now, CRUISE_SETTLE_MS); break;
    case 3:
      fLeftCm = probeCm();
      cruisePhase(4, RIGHT_ROTATE, now, 2 * CRUISE_PROBE_MS);
      break;
    case 4: cruisePhase(5, STOP, now, CRUISE_SETTLE_MS); break;
    case 5: {
      float fRightCm = probeCm();
      if (fLeftCm < CRUISE_AVOID_CM && fRightCm < CRUISE_AVOID_CM) {
        cruisePhase(6, RIGHT_ROTATE, now, 3 * CRUISE_PROBE_MS);  // 两边都堵：掉头
      } else if (fLeftCm > fRightCm) {
        cruisePhase(6, LEFT_ROTATE, now, 2 * CRUISE_PROBE_MS);
      } else {
        cruisePhase(0, FORWARD, now, 0);
      }
      break;
    }
    case 7: {  // 压线后退完：往没压线的一侧转（只有左压线 → 右转；只有右 → 左转；其他随机）
      uint8_t st = uWallSide == 1 ? RIGHT_ROTATE : uWallSide == 4 ? LEFT_ROTATE
                 : (random(2) ? LEFT_ROTATE : RIGHT_ROTATE);
      cruisePhase(8, st, now, random(WALL_TURN_MIN_MS, WALL_TURN_MAX_MS));
      break;
    }
    default: cruisePhase(0, FORWARD, now, 0); break;
  }
}

/**
 * @brief v3：每 uReportMs 打印一行：T,左,中,右,超声波cm,运动状态,巡航阶段,避障次数,压线次数
 * 拔掉摄像头线时经 USB 看（离线脚本的烧录步骤会读它测胶带对比度）。
 */
void reportSensors(unsigned long now) {
  if (!uReportMs || now - ulLastReportMs < uReportMs) return;
  ulLastReportMs = now;
  Serial.print("T,");
  Serial.print(analogRead(L_TRACK_PIN));
  Serial.print(',');
  Serial.print(analogRead(M_TRACK_PIN));
  Serial.print(',');
  Serial.print(analogRead(R_TRACK_PIN));
  Serial.print(',');
  Serial.print(getDistanceCm(), 0);
  Serial.print(',');
  Serial.print(uCurCarState);
  Serial.print(',');
  Serial.print(iCruiseSpeed ? uCruisePhase : 255);
  Serial.print(',');
  Serial.print(uAvoids);
  Serial.print(',');
  Serial.println(uWallHits);
}
